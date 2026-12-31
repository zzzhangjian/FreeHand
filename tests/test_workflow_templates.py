"""M2 draft plans are bound to a saved template version and validated without running agents."""
import threading

import pytest

from fakes import FakeResponses, call, say
from freehand import session, workflow_templates
from freehand.workflow_executors import TaskError
from repl_driver import wait_until
import test_server
from test_workbench import git
from test_workflows import goal

client = test_server.client


def test_templates_bind_inputs_without_creating_a_task(client):
    status, data = client.request("/api/workflow-templates")
    assert status == 200
    templates = data["templates"]
    assert len(templates) == 4
    for template in templates:
        body = {"template": template["id"], "version": template["version"],
                "goal": "Review the sample", "materials": "Selected excerpt", "nodes": []}
        status, plan = client.request("/api/workflow-templates/plan", body)
        assert status == 200
        assert plan["nodes"] == template["nodes"]
        assert plan["inputs"] == {"goal": "Review the sample", "materials": "Selected excerpt"}
        assert client.request("/api/tasks", goal(template=template["id"]))[0] == 409
    assert client.request("/api/workflow-templates/plan", {"template": "code-review", "version": 2})[0] == 404
    assert client.request("/api/workflow-templates/plan", body, token=False)[0] == 403
    assert client.request("/api/tasks?all=1")[1]["items"] == []
    assert not client.request("/api/ping")[1]["busy"]


@pytest.mark.parametrize("problem", ["depth", "parent cycle", "dependency cycle", "missing parent",
                                     "missing dependency", "required node", "exactly one root"])
def test_invalid_plan_is_rejected(problem):
    template = workflow_templates.catalog()[0]
    nodes, depth = template["nodes"], template["max_depth"]
    required = {node["id"] for node in nodes}
    if problem == "depth":
        depth = 1
    elif problem == "parent cycle":
        nodes[1]["parent"], nodes[2]["parent"] = nodes[2]["id"], nodes[1]["id"]
    elif problem == "dependency cycle":
        nodes[1]["dependencies"] = [nodes[0]["id"]]
    elif problem == "missing parent":
        nodes[1]["parent"] = "missing"
    elif problem == "missing dependency":
        nodes[1]["dependencies"] = ["missing"]
    elif problem == "required node":
        nodes[1]["required"] = False
    elif problem == "exactly one root":
        nodes[1]["parent"] = None
    with pytest.raises(TaskError, match=problem):
        workflow_templates.validate_plan(nodes, depth, required=required)


@pytest.mark.parametrize("outcome", ["completed", "failed", "stopped"])
def test_review_runs_two_independent_nodes_before_summary(client, outcome):
    release = threading.Event()
    material = "diff --git a/demo.txt b/demo.txt\n-old\n+new"

    def review(request):
        prompt = str(request["input"])
        assert release.wait(10)
        if "correctness problems" in prompt:
            return [call("bash", 1, command="echo forbidden")] if outcome == "failed" else [say("Correctness evidence")]
        return [say("Coverage evidence")]

    fake = FakeResponses([review, review, [say("Combined review")]])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        body = goal(template="code-review", version=1, executor="model", connection="current", model="gpt-test",
                    materials=material, approval="full")
        path = f"/api/tasks/{body['id']}"
        code, task = client.request("/api/tasks", body)
        assert code == 200 and task["depth"] == 2
        wait_until(lambda: len(fake.requests) == 2)
        assert client.request("/api/tasks", body)[1]["id"] == body["id"]
        assert len(client.request("/api/tasks")[1]["items"]) == 1
        if outcome == "stopped":
            assert client.request(path + "/stop", {})[0] == 200
            wait_until(lambda: client.request(path)[1]["status"] == outcome, timeout=5)
        else:
            release.set()
            wait_until(lambda: client.request(path)[1]["status"] == outcome)
        task = client.request(path)[1]
        events = [event for event in task["events"] if event["kind"] == "node"]
        states = {event["node"]: event["status"] for event in events}
        assert all(request["tools"] == [] for request in fake.requests)
        assert len(fake.requests) == (3 if outcome == "completed" else 2)
        branches = [str(request["input"]) for request in fake.requests[:2]]
        assert all("+new" in branch and " evidence" not in branch.split("Materials:")[-1] for branch in branches)
        assert sum("correctness problems" in branch for branch in branches) == 1
        assert sum("insufficient test coverage" in branch for branch in branches) == 1
        if outcome == "completed":
            assert states == dict.fromkeys(("lead", "correctness", "coverage"), "completed")
            assert task["result"]["output"] == "Combined review"
            assert task["result"]["usage"] == {"input_tokens": 3003, "output_tokens": 150}
            summary = str(fake.requests[2]["input"])
            assert "Correctness evidence" in summary and "Coverage evidence" in summary
            assert next(i for i, e in enumerate(events) if e["node"] == "lead") == 4
        elif outcome == "failed":
            assert states == {"lead": "blocked", "correctness": "failed", "coverage": "completed"}
        else:
            assert states == dict.fromkeys(("lead", "correctness", "coverage"), "stopped")
        assert not client.request("/api/ping")[1]["busy"]
    finally:
        release.set()
        fake.close()


def test_review_diff_returns_tracked_patch_without_starting_tasks(client):
    cwd = client.hub.cwd
    git(cwd, "init")
    target = cwd / "demo.txt"
    target.write_text("old\n")
    git(cwd, "add", "demo.txt")
    git(cwd, "commit", "-m", "Start sample")
    target.write_text("new\n")
    (cwd / "untracked.txt").write_text("untracked material")
    code, data = client.request("/api/workflow-templates/review-diff")
    assert code == 200
    assert "-old\n+new" in data["patch"]
    assert "untracked" not in data["patch"]
    assert client.request("/api/tasks?all=1")[1]["items"] == []


@pytest.mark.parametrize("level,reason", [("ask", "ask"), ("auto", "matched"), ("full", "full")])
def test_review_approval_paths(client, level, reason):
    fake = FakeResponses([[say("one")], [say("two")], [say("summary")]])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        body = goal(template="code-review", version=1, executor="model", connection="current", model="gpt-test",
                    materials="diff --git a/a b/a\n@@ -1 +1 @@\n-old\n+new")
        if level != "ask":
            body["approval"] = level
        path = f"/api/tasks/{body['id']}"
        code, task = client.request("/api/tasks", body)
        assert code == 200
        event = task["events"][0]
        assert event["kind"] == "approval" and event["reason"] == reason
        assert event["actor"] == ("policy" if level == "auto" else "user")
        if level == "ask":
            assert task["status"] == "pending" and not fake.requests
            client.request(path + "/review", {})
            assert client.hub.tasks.sidebar()[task["project"]]["items"][0]["review_since"]
            decision = {"decision": "approve", "scope": event["scope"]}
            assert client.request(path + "/approval", {**decision, "scope": "old"})[0] == 409
            assert client.request(path + "/approval", {**decision, "goal": "new"})[0] == 400
            assert not fake.requests
            assert client.request(path + "/approval", decision)[0] == 200
            assert client.request(path + "/approval", decision)[0] == 200
        wait_until(lambda: client.request(path)[1]["status"] == "completed")
        events = client.request(path)[1]["events"]
        assert sum(e.get("decision") == "approved" for e in events) == 1
        assert len(fake.requests) == 3
    finally:
        fake.close()


@pytest.mark.parametrize("choice", ["stop", "reject", "edit"])
def test_approval_fallback_and_stale_decisions(client, choice):
    fake = FakeResponses([])
    try:
        config = {"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"}
        session.write_settings(config)
        body = goal(template="code-review", version=1, executor="model", connection="current", model="gpt-test",
                    approval="auto", goal="Review and push changes", materials="some notes")
        path = f"/api/tasks/{body['id']}"
        assert client.request("/api/tasks", {**body, "approval": "other"})[0] == 400
        task = client.request("/api/tasks", body)[1]
        assert task["status"] == "pending" and task["events"][0]["reason"] == "uncertain"
        decision = {"decision": "approve", "scope": task["events"][0]["scope"]}
        session.write_settings({**config, "api_base": fake.url + "/v2"})
        assert client.request(path + "/approval", decision)[0] == 409
        session.write_settings(config)
        if choice == "stop":
            assert client.request(path + "/stop", {})[1]["status"] == "stopped"
        else:
            response = client.request(path + "/approval", {**decision, "decision": choice})
            assert response[1]["status"] == "rejected"
        assert client.request(path + "/approval", decision)[0] == 409
        assert not client.request(path)[1]["review_since"]
        assert not fake.requests
    finally:
        fake.close()


def test_review_policy_checks_intent_and_falls_back_when_unavailable(monkeypatch):
    from freehand import workflow_approval

    patch = "diff --git a/main.py b/main.py\n@@ -1,2 +1,2 @@\n-old\n+new"
    data = {"approval": "auto", "goal": "审查当前改动，为每项发现提供证据。", "materials": patch}
    assert workflow_approval.initial_decision(data) == ("approved", "policy", "matched")
    for change in ({"goal": "审查改动并推送"}, {"materials": "diff --git a/a b/a"}, {"goal": "Review and publish"}):
        assert workflow_approval.initial_decision({**data, **change}) == ("pending", "policy", "uncertain")

    def unavailable(*args):
        raise RuntimeError

    monkeypatch.setattr(workflow_approval, "matches_review", unavailable)
    assert workflow_approval.initial_decision(data) == ("pending", "policy", "unavailable")
