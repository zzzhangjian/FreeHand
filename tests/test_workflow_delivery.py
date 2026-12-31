"""Offline integration of the built-in workflows, including isolated three-level delivery."""
from pathlib import Path
import threading

import pytest

from fakes import FakeResponses, say
from freehand import session
from repl_driver import wait_until
import test_server
from test_workbench import git
from test_workflows import goal

client = test_server.client


def start(client, fake, template, **options):
    session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
    body = goal(template=template, version=1, executor="model", connection="current", model="lead",
                goal="Deliver the requested result", **options)
    status, task = client.request("/api/tasks", body)
    assert status == 200, task
    return task


def finish(client, task):
    path = f"/api/tasks/{task['id']}"
    wait_until(lambda: client.request(path)[1]["status"] != "running", timeout=12)
    return client.request(path)[1]


def repo(client):
    project = client.hub.cwd
    git(project, "init")
    (project / "sample.txt").write_text("old\n")
    git(project, "add", "sample.txt")
    git(project, "commit", "-m", "base")
    (project / "sample.txt").write_text("local edits\n")
    return project


PLAN = '{"requirements":"spec","build":"implement and check","review":"independent check"}'
BUILD = '{"implement":"edit sample","test":"verify sample"}'
PATCH = "diff --git a/sample.txt b/sample.txt\n--- a/sample.txt\n+++ b/sample.txt\n@@ -1 +1 @@\n-old\n+candidate\n"
PASS = '{"passed":true,"report":"checks passed"}'
FAIL = '{"passed":false,"report":"fix the edge case"}'
ACCEPT = '{"accept":"final result"}'


def test_three_levels_pin_patch_and_invalidate_downstream_on_rework(client):
    project = repo(client)
    steps = [PLAN, "original specification", BUILD, PATCH, PASS, "original build", FAIL, ACCEPT,
             BUILD, PATCH.replace("candidate", "revised"), PASS, "revised build", PASS, ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        route = {"executor": "model", "model": "pinned-developer", "connection": "current"}
        task = start(client, fake, "feature-delivery", approval="auto", bindings={"implement": route})
        assert task["status"] == "pending" and not fake.requests
        assert task["depth"] == 3 and len(task["workflow"]["nodes"]) == 6
        event = task["events"][0]
        assert event["action"] == "feature-delivery" and event["base"] == git(project, "rev-parse", "HEAD").strip()
        decision = {"scope": event["scope"], "decision": "approve"}
        assert client.request(f"/api/tasks/{task['id']}/approval", decision)[0] == 200
        task = finish(client, task)
        assert task["status"] == "completed", task["result"]
        assert len(fake.requests) == len(steps)
        assert [i for i, r in enumerate(fake.requests) if r["model"] == "pinned-developer"] == [3, 9]
        assert "fix the edge case" in str(fake.requests[9]["input"])
        assert "original specification" in str(fake.requests[12]["input"])
        assert "+revised" in str(fake.requests[12]["input"]) and "+candidate" not in str(fake.requests[12]["input"])
        assert "checks passed" in str(fake.requests[12]["input"])
        events = [e for e in task["events"] if e["kind"] == "node"]
        versions = [(e["node"], e["result"]["artifact"]) for e in events if e["status"] == "completed"
                    and "artifact" in e["result"]]
        assert [k for k, v in versions] == ["implement", "test", "build", "review"] * 2 + ["lead"]
        for index, value in enumerate(("candidate", "revised")):
            artifact = versions[index * 4][1]
            assert artifact["version"] == index + 1
            assert all(v == artifact for _, v in versions[index * 4:index * 4 + 4])
            assert (Path(artifact["workspace"]) / "sample.txt").read_text() == value + "\n"
        assert versions[-1][1] == versions[-2][1]
        assert (project / "sample.txt").read_text() == "local edits\n"
        assert not git(project, "diff", "--cached")
    finally:
        fake.close()


def test_changed_head_invalidates_delivery_before_planning(client):
    project = repo(client)
    fake = FakeResponses([])
    try:
        task = start(client, fake, "feature-delivery")
        git(project, "commit", "-am", "new base")
        decision = {"scope": task["events"][0]["scope"], "decision": "approve"}
        assert client.request(f"/api/tasks/{task['id']}/approval", decision)[0] == 409
        assert not fake.requests
    finally:
        fake.close()


def test_delivery_refuses_unapplicable_patch_and_blocks_consumers(client):
    project = repo(client)
    fake = FakeResponses([[say(s)] for s in (PLAN, "specification", BUILD, PATCH.replace("-old", "-unrelated"))])
    try:
        task = finish(client, start(client, fake, "feature-delivery", approval="full"))
        assert task["status"] == "failed", task
        assert {e["node"] for e in task["events"] if e.get("status") == "blocked"} == {
            "lead", "review", "test", "build"}
        assert len(fake.requests) == 4 and (project / "sample.txt").read_text() == "local edits\n"
    finally:
        fake.close()


def test_draft_review_rechecks_revision_and_surfaces_unresolved_feedback(client):
    plan = '{"draft":"write","review":"critique","revise":"correct","verify":"check"}'
    steps = [plan, "draft one", "checklist", "draft two", FAIL, ACCEPT, "draft three", FAIL, ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        task = finish(client, start(client, fake, "draft-review", approval="full"))
        assert task["status"] == "failed" and "fix the edge case" in task["result"]["error"]
        assert all(text in str(fake.requests[6]["input"]) for text in ("draft one", "checklist", "draft two"))
        assert "draft three" in str(fake.requests[7]["input"]) and "draft two" not in str(fake.requests[7]["input"])
        assert len(fake.requests) == len(steps)
    finally:
        fake.close()


def test_division_parallel_branches_return_to_coordinator(client):
    barrier = threading.Barrier(2)

    def branch(request):
        barrier.wait(timeout=5)
        return [say("first result" if "research" in str(request["input"]) else "second result")]

    fake = FakeResponses([[say('{"first":"research","second":"compare"}')], branch, branch, [say(ACCEPT)]])
    try:
        task = finish(client, start(client, fake, "task-division", approval="full"))
        assert task["status"] == "completed", task
        assert task["result"]["output"] == "final result"
        assert all(text in str(fake.requests[3]["input"]) for text in ("first result", "second result"))
    finally:
        fake.close()


def test_third_level_agent_checks_patched_files_in_isolation(client, tmp_path, monkeypatch):
    from test_workflows import fake_cli

    project = repo(client)
    fake_cli(monkeypatch, tmp_path, """
from pathlib import Path
import json, sys
assert sys.argv[1:] == ["pi", "pinned-test"]
assert "candidate" in sys.stdin.read()
actual = Path("sample.txt").read_text()
assert actual == "candidate\\n"
text = json.dumps(dict(passed=True, report="sample content matched"))
message = dict(role="assistant", content=[dict(type="text", text=text)], stopReason="stop")
print(json.dumps(dict(type="agent_end", messages=[message])))
""")
    steps = [PLAN, "specification", BUILD, PATCH, "verified", PASS, ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        task = start(client, fake, "feature-delivery", approval="full",
                     bindings={"test": {"executor": "pi", "model": "pinned-test"}})
        task = finish(client, task)
        assert task["status"] == "completed", task["result"]
        assert "sample content matched" in str(fake.requests[-1]["input"])
        assert (project / "sample.txt").read_text() == "local edits\n"
    finally:
        fake.close()


def test_modified_candidate_is_rejected_before_review(client, tmp_path):
    from freehand.workflow_delivery import Delivery, base_commit
    from freehand.workflow_executors import TaskError

    project = repo(client)
    delivery = Delivery(project, tmp_path / "workspace", base_commit(project))
    delivery.workspace("implement")
    delivery.apply(PATCH)
    path = delivery.workspace("test") / "sample.txt"
    path.write_text("changed outside workflow\n")
    with pytest.raises(TaskError, match="workspace changed"):
        delivery.workspace("review")


def test_atomic_parent_budget():
    from concurrent.futures import ThreadPoolExecutor
    from freehand.workflow_budget import CallBudget
    from freehand.workflow_executors import TaskError

    budget = CallBudget(5)
    barrier = threading.Barrier(2)

    def reserve(parent):
        barrier.wait(timeout=3)
        try:
            budget.reserve(parent, 4)
            return parent
        except TaskError:
            return None

    with ThreadPoolExecutor(2) as pool:
        winners = list(filter(None, pool.map(reserve, ("first", "second"))))
    assert len(winners) == 1
    budget.settle(winners[0], 4, started=False)
    budget.reserve("build", 5)
    budget.settle("build", 5, started=True)
    with pytest.raises(TaskError):
        budget.reserve("lead")


def test_limits_stop_before_overrun_even_with_full_access(client):
    fake = FakeResponses([[say('{"first":"research","second":"compare"}')], [say("one")], [say("two")]])
    try:
        task = start(client, fake, "task-division", approval="full", limits={"calls": 3, "parallel": 1})
        task = finish(client, task)
        assert task["status"] == "failed" and "call limit" in task["result"]["error"]
        assert len(fake.requests) == 3
        assert [e["node"] for e in task["events"] if e["kind"] == "call"] == ["lead", "first", "second"]
    finally:
        fake.close()


@pytest.mark.parametrize("limits", [{"nodes": 2}, {"depth": 1}, {"seconds": 0}, {"parallel": True}, {"usd": 1}])
def test_invalid_limits_do_not_create_task(client, limits):
    body = goal(template="task-division", version=1, executor="model", connection="current", model="lead",
                limits=limits)
    assert client.request("/api/tasks", body)[0] in (400, 409)
    assert not client.request("/api/tasks?all=1")[1]["items"]


def test_disabled_revisions_preserve_failed_check(client):
    steps = ['{"draft":"write","review":"check","revise":"edit","verify":"verify"}',
             "draft", "comments", "edited", FAIL, ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        task = start(client, fake, "draft-review", approval="full", limits={"revisions": 0})
        result = finish(client, task)
        assert result["status"] == "failed" and "fix the edge case" in result["result"]["error"]
        assert len(fake.requests) == len(steps)
    finally:
        fake.close()


DELEGATE = '{"delegate":"check totals","reason":"independent calculation"}'


def test_single_slot_delegation_inherits_route_and_resumes(client):
    steps = ['{"first":"research","second":"compare"}', DELEGATE, "comparison", "verified totals",
             "accepted totals", ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        binding = {"executor": "model", "connection": "current", "model": "worker"}
        task = start(client, fake, "task-division", approval="full", delegates=["first"],
                     bindings={"first": binding}, limits={"parallel": 1})
        task = finish(client, task)
        assert task["status"] == "completed", task["result"]
        assert [r["model"] for r in fake.requests] == ["lead", "worker", "lead", "worker", "worker", "lead"]
        assert "Describe future assignments only" in str(fake.requests[0]["input"])
        assert "scheduler completed your one delegation" in str(fake.requests[4]["input"])
        assert "verified totals" in str(fake.requests[4]["input"])
        assert '"assignment": "research"' in str(fake.requests[4]["input"])
        assert '"child_assignment": "check totals"' in str(fake.requests[4]["input"])
        assert "delegated_results" in str(fake.requests[5]["input"])
        assert '"delegation_count": 1' in str(fake.requests[5]["input"])
        assert "accepted totals" in str(fake.requests[5]["input"])
        assert "comparison" not in str(fake.requests[3]["input"])
        replay = client.request(f"/api/tasks/{task['id']}?after={task['events'][-1]['seq']}")[1]
        assert replay["depth"] == 3 and replay["children"][0]["binding"] == binding
        assert replay["events"] == []
        child = next(e for e in task["events"] if e.get("node") == "first-child")
        assert child["result"]["parent"] == "first" and child["result"]["depth"] == 3
        assert child["result"]["reason"] == "independent calculation"
    finally:
        fake.close()


@pytest.mark.parametrize("roles,limits,request_text", [
    ([], {}, DELEGATE), (["first"], {"depth": 2}, DELEGATE), (["first"], {"nodes": 3}, DELEGATE),
    (["first"], {"calls": 3}, DELEGATE), (["first"], {}, '{"delegate":"a","reason":"b","executor":"codex"}'),
])
def test_reject_delegation_before_call(client, roles, limits, request_text):
    fake = FakeResponses([[say('{"first":"research","second":"compare"}')], [say(request_text)], [say("other")]])
    try:
        task = start(client, fake, "task-division", approval="full", delegates=roles, limits={"parallel": 1, **limits})
        task = finish(client, task)
        assert task["status"] == "failed"
        assert len(fake.requests) == 3
        assert not any(e.get("node") == "first-child" for e in task["events"])
    finally:
        fake.close()


def test_child_cannot_create_fourth_level(client):
    steps = ['{"first":"research","second":"compare"}', DELEGATE, "comparison", DELEGATE]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        task = start(client, fake, "task-division", approval="full", delegates=["first"], limits={"parallel": 1})
        task = finish(client, task)
        assert task["status"] == "failed" and len(task["children"]) == 1
        assert task["depth"] == 3 and len(fake.requests) == 4
        assert any(e.get("node") == "first" and e.get("status") == "blocked" for e in task["events"])
    finally:
        fake.close()


def test_both_contributors_can_delegate_without_holding_worker_slots(client):
    barrier = threading.Barrier(2)

    def branch(request):
        prompt = str(request["input"])
        if "You may delegate" in prompt:
            barrier.wait(timeout=5)
            return [say(DELEGATE)]
        if "Complete only this delegated" in prompt:
            return [say("child evidence")]
        assert "child evidence" in prompt
        return [say("verified")]

    steps = [[say('{"first":"research","second":"compare"}')], *([branch] * 6), [say(ACCEPT)]]
    fake = FakeResponses(steps)
    try:
        task = start(client, fake, "task-division", approval="full", delegates=["first", "second"],
                     limits={"nodes": 5, "calls": 8})
        task = finish(client, task)
        assert task["status"] == "completed", task["result"]
        assert {c["parent"] for c in task["children"]} == {"first", "second"}
        assert '"delegation_count": 2' in str(fake.requests[-1]["input"])
        assert len(fake.requests) == 8
    finally:
        fake.close()


def test_plan_review_lock_revision_and_cross_executor_child(client, tmp_path, monkeypatch):
    from test_workflows import fake_cli

    fake_cli(monkeypatch, tmp_path, """
import json, sys
assert sys.argv[1:] == ["codex", "worker"]
prompt = sys.stdin.read()
assert "new focus" in prompt
answer = "verified" if "child evidence" in prompt else '{"delegate":"check","reason":"need evidence"}'
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":answer}}))
print(json.dumps({"type":"turn.completed"}))
""")
    fake = FakeResponses([[say('{"first":"research","second":"compare"}')], [say("second")],
                          [say("child evidence")], [say(ACCEPT)]])
    try:
        task = start(client, fake, "task-division", approval="full", limits={"parallel": 1}, delegates=["first"],
                     bindings={"first": {"executor": "codex", "model": "worker"}},
                     routing={"review": True, "locks": ["first"], "children": {"first": "lead"}})
        path = f"/api/tasks/{task['id']}"
        wait_until(lambda: any(e["kind"] == "plan_change" for e in client.request(path)[1]["events"]))
        body = {"version": 1, "focus": {"first": "new focus", "second": "compare"},
                "routes": {"first": "first", "second": "second"}}
        assert client.request(path + "/revision", {**body, "version": 0})[0] == 409
        assert client.request(path + "/revision", {**body, "routes": dict.fromkeys(body["routes"], "second")})[0] == 409
        assert len(fake.requests) == 1
        assert client.request(path + "/revision", body)[0] == 200
        task = finish(client, task)
        assert task["status"] == "completed", task
        assert task["children"][0]["binding"]["executor"] == "model"
        assert "verified" in str(fake.requests[-1]["input"])
    finally:
        fake.close()


def test_failed_role_reassigned_once_without_repeating_sibling(client):
    from fakes import call

    fake = FakeResponses([[say('{"first":"research","second":"compare"}')],
                          [call("bash", 1, command="echo blocked")], [say("second")],
                          [say("replacement")], [say(ACCEPT)]])
    try:
        task = start(client, fake, "task-division", approval="full", limits={"parallel": 1},
                     bindings={"first": {"executor": "model", "model": "original", "connection": "current"}},
                     routing={"fallback": {"first": "lead"}})
        task = finish(client, task)
        assert task["status"] == "completed", task
        assert [r["model"] for r in fake.requests] == ["lead", "original", "lead", "lead", "lead"]
        assert sum(e.get("actor") == "fallback" for e in task["events"]) == 1
        assert "replacement" in str(fake.requests[-1]["input"])
    finally:
        fake.close()


def test_disallow_locked_fallback_and_child_tool_escalation(client):
    body = goal(template="task-division", version=1, executor="model", connection="current", model="lead",
                bindings={"second": {"executor": "codex"}}, delegates=["first"], approval="full")
    for policy in ({"locks": ["first"], "fallback": {"first": "second"}}, {"children": {"first": "second"}}):
        assert client.request("/api/tasks", {**body, "routing": policy})[0] == 409


def test_cross_cli_child_returns_to_parent(client, tmp_path, monkeypatch):
    from test_workflows import fake_cli

    fake_cli(monkeypatch, tmp_path, """
import json, sys
name, model = sys.argv[1:]
prompt = sys.stdin.read()
if name == "claude":
    answer = "checked detail" if "delegated subtask" in prompt else "other contributor"
    print(json.dumps(dict(type="result", subtype="success", result=answer)))
else:
    assert name == "codex"
    answer = "checked by child" if "checked detail" in prompt else '{"delegate":"check","reason":"verify"}'
    print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":answer}}))
    print(json.dumps({"type":"turn.completed"}))
""")
    fake = FakeResponses([[say('{"first":"research","second":"compare"}')], [say(ACCEPT)]])
    try:
        task = start(client, fake, "task-division", approval="full", delegates=["first"],
                     bindings={"first": {"executor": "codex"}, "second": {"executor": "claude"}},
                     routing={"children": {"first": "second"}})
        task = finish(client, task)
        assert task["status"] == "completed", task
        assert task["children"][0]["binding"]["executor"] == "claude"
        assert "checked by child" in str(fake.requests[-1]["input"])
    finally:
        fake.close()


def test_delegation_permission_and_worker_claims_do_not_count_as_dispatches(client):
    steps = ['{"first":"research","second":"compare"}', "I delegated twice", "comparison", ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        task = start(client, fake, "task-division", approval="full", delegates=["first"], limits={"parallel": 1})
        task = finish(client, task)
        assert task["status"] == "completed" and task["children"] == []
        assert '"delegation_count": 0' in str(fake.requests[-1]["input"])
    finally:
        fake.close()


def test_designer_parallel_pair_waits_for_both_before_join(client):
    barrier = threading.Barrier(2)

    def branch(request):
        barrier.wait(timeout=5)
        return [say("A complete" if "Assignment: Alpha" in str(request["input"]) else "B complete")]

    tree = {"added": [{"id": "extra1", "role": "Alpha", "parent": "lead"},
                      {"id": "extra2", "role": "Beta", "parent": "lead"},
                      {"id": "extra3", "role": "Merge", "parent": "lead", "kind": "join"}],
            "dependencies": {"extra1": ["first", "second"], "extra2": ["first", "second"],
                             "extra3": ["extra1", "extra2"]}}
    fake = FakeResponses([[say('{"first":"read","second":"check"}')], [say("one")], [say("two")],
                          branch, branch, [say(ACCEPT)]])
    try:
        task = finish(client, start(client, fake, "task-division", approval="full", tree=tree))
        assert task["status"] == "completed", task["result"]
        assert len(fake.requests) == 6
        assert all(text in str(fake.requests[-1]["input"]) for text in ("A complete", "B complete"))
        done = [e["node"] for e in task["events"] if e["kind"] == "node" and e["status"] == "completed"]
        assert done[-2:] == ["extra3", "lead"]
    finally:
        fake.close()


def test_final_delivery_review_and_revision(client):
    from freehand.workflow_edits import SUPPORTED

    if not SUPPORTED:
        pytest.skip("requires directory descriptors")
    project = repo(client)
    steps = [PLAN, "spec", BUILD, PATCH, FAIL, "build", PASS, ACCEPT,
             BUILD, PATCH.replace("candidate", "fixed"), PASS, "rechecked", PASS, ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        task = finish(client, start(client, fake, "feature-delivery", approval="full"))
        assert task["status"] == "completed", task["result"]
        artifact = task["result"]["artifact"]
        assert artifact["version"] == 2
        assert task["result"]["delivery"]["reports"] == {"test": "checks passed", "review": "checks passed"}
        route = "/api/tasks/" + task["id"]
        session.set_trust(project, True)

        def preview():
            status, data = client.request(route + "/edits", {"action": "preview"})
            assert status == 200, data
            return data["files"][0]

        def apply(token):
            return client.request(route + "/edits", {"action": "apply", "token": token})[0]

        assert "Local changes" in preview()["error"]
        sample = project / "sample.txt"
        sample.write_text("old\n")
        change = preview()
        assert change["old"] == "old\n" and change["new"] == "fixed\n"
        candidate = Path(artifact["workspace"]) / "sample.txt"
        candidate.write_text("unreviewed\n")
        assert apply(change["token"]) == 409 and sample.read_text() == "old\n"
        candidate.write_text("fixed\n")
        assert apply(preview()["token"]) == 200
        assert sample.read_text() == "fixed\n" and not git(project, "diff", "--cached")
        assert preview()["decision"] == "apply"
        revision = start(client, fake, "feature-delivery", rework_of=task["id"], materials="Add test cases")
        assert revision["status"] == "pending"
        assert client.request(route)[1]["superseded_by"] == revision["id"]
        assert client.request(route + "/edits", {"action": "preview"})[0] == 409
    finally:
        fake.close()


def test_delivery_new_file_and_changed_commit(client):
    from freehand.workflow_edits import SUPPORTED

    if not SUPPORTED:
        pytest.skip("requires directory descriptors")
    project = repo(client)
    extra = ("diff --git a/new.txt b/new.txt\nnew file mode 100644\n--- /dev/null\n"
             "+++ b/new.txt\n@@ -0,0 +1 @@\n+hello\n")
    steps = [PLAN, "spec", BUILD, PATCH + extra, PASS, "checked", PASS, ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        task = finish(client, start(client, fake, "feature-delivery", approval="full"))
        assert task["result"]["delivery"]["count"] == 2
        session.set_trust(project, True)
        path = "/api/tasks/" + task["id"]
        endpoint = path + "/edits"
        items = client.request(endpoint, {"action": "preview"})[1]["files"]
        new, conflict = items
        assert new["path"] == "new.txt" and conflict["path"] == "sample.txt" and conflict["error"]
        assert client.request(endpoint, {"action": "apply", "token": new["token"]})[0] == 200
        assert client.request(path)[1]["decisions"] == {"new.txt": "apply"}
        assert (project / "new.txt").read_text() == "hello\n"
        assert (project / "sample.txt").read_text() == "local edits\n"
        git(project, "commit", "-am", "change base")
        assert client.request(endpoint, {"action": "preview"})[0] == 409
    finally:
        fake.close()
