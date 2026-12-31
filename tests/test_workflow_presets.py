"""M4 template versions are scoped to a project or reusable across projects."""
import json
from urllib.parse import urlencode

import test_server
from test_workflow_delivery import ACCEPT, finish, start
from test_workflow_m3 import PLAN, responses
from test_workflows import goal

client = test_server.client
PATH = "/api/workflow-templates/saved"


def library(client, project=None):
    path = PATH + ("?" + urlencode({"cwd": str(project)}) if project else "")
    return client.request(path)[1]["templates"]


def test_project_copy_versions_and_conflict(client, tmp_path):
    project = str(client.hub.cwd)
    other = tmp_path / "other"
    other.mkdir()
    body = dict(name="Delivery", template="feature-delivery", version=1, cwd=project)
    status, saved = client.request(PATH, body)
    assert status == 200 and saved["revision"] == 1
    assert not library(client) and not library(client, other)
    assert library(client, project) == [saved]
    change = dict(name="Updated", id=saved["id"], revision=1, cwd=project, limits={"calls": 12})
    assert client.request(PATH, {**change, "cwd": str(other)})[0] == 409
    assert client.request(PATH, {**change, "limits": {"depth": 2}})[0] == 409
    status, updated = client.request(PATH, change)
    assert status == 200 and updated["revision"] == 2
    assert updated["preset"]["limits"]["calls"] == 12
    assert client.request(PATH, change)[0] == 409
    assert library(client, project) == [updated]
    assert client.request(PATH, {**body, "version": 55})[0] == 404
    assert client.request(PATH, {**body, "approval": "full"})[0] == 400
    assert client.request(PATH, body, token=False)[0] == 403


def test_completed_run_reuse_excludes_inputs_and_permissions(client, tmp_path):
    fake = responses(PLAN, "one", "two", ACCEPT)
    try:
        binding = {"executor": "model", "connection": "current", "model": "worker"}
        task = start(client, fake, "task-division", approval="full", delegates=["first"], materials="private sample",
                     routing={"locks": ["first"]}, bindings={"first": binding})
        task = finish(client, task)
        assert task["status"] == "completed"
        body = {"name": "Portable", "task": task["id"]}
        status, saved = client.request(PATH, body)
        assert status == 200, saved
        assert library(client, tmp_path) == [saved]
        config = saved["preset"]
        assert config["bindings"] == {"first": binding}
        assert config["routing"] == {"locks": ["first"]}
        assert not config.keys() & {"source", "goal", "materials", "approval", "delegates", "id"}
        for private in (task["goal"], task["materials"], task["id"], str(client.hub.cwd), fake.url):
            assert private not in json.dumps(saved)
        status, pending = client.request("/api/tasks", goal(**config, cwd=str(tmp_path), goal="Different goal"))
        assert status == 200 and pending["status"] == "pending" and pending["approval"] == "ask"
        assert client.request(PATH, {**body, "task": pending["id"]})[0] == 409
        assert len(fake.requests) == 4
    finally:
        fake.close()


def test_review_copy_keeps_coordination_without_routing_or_patch(client):
    fake = responses('{"correctness":"bounds","coverage":"tests"}', "ok", "missing test", ACCEPT)
    try:
        task = start(client, fake, "code-review", approval="full", coordinate=True, materials="original patch")
        finished = finish(client, task)
        assert finished["status"] == "completed", finished["result"]
        status, saved = client.request(PATH, {"name": "Review", "task": task["id"]})
        assert status == 200
        config = saved["preset"]
        assert config["coordinate"] and "routing" not in config and "materials" not in config
        status, copy = client.request("/api/tasks", goal(**config, materials="different patch"))
        assert status == 200 and copy["status"] == "pending"
        assert copy["bindings"]["lead"]["model"] == "lead"
    finally:
        fake.close()


def test_tree_roundtrip_and_dependency_dispatch(client):
    tree = {"added": [{"id": "extra1", "parent": "first", "role": "Audit subtotal"}],
            "dependencies": {"extra1": ["second"]}}
    status, saved = client.request(PATH, dict(name="Audit", template="task-division", version=1, tree=tree))
    assert status == 200 and saved["max_depth"] == 3
    config = library(client)[0]["preset"]
    assert config["tree"] == tree
    fake = responses(PLAN, "intermediate sum", "audit evidence", "accepted", ACCEPT)
    try:
        worker = dict(executor="model", connection="current", model="auditor")
        task = start(client, fake, "task-division", tree=config["tree"], bindings={"extra1": worker})
        assert task["status"] == "pending" and not fake.requests
        decision = {"decision": "approve", "scope": task["events"][0]["scope"]}
        assert client.request(f"/api/tasks/{task['id']}/approval", decision)[0] == 200
        task = finish(client, task)
        assert task["status"] == "completed", task["result"]
        assert task["workflow"]["nodes"] == saved["nodes"]
        assert fake.requests[2]["model"] == "auditor"
        assert "Audit subtotal" in str(fake.requests[2]["input"])
        assert "intermediate sum" in str(fake.requests[2]["input"])
        assert "Audit subtotal" in str(fake.requests[3]["input"])
        assert "audit evidence" in str(fake.requests[3]["input"])
        assert "audit evidence" in str(fake.requests[4]["input"])
        assert len(fake.requests) == 5
        status, copy = client.request(PATH, {"task": task["id"], "name": "Reuse"})
        assert status == 200 and copy["preset"]["tree"] == tree
        assert copy["preset"]["bindings"]["extra1"] == worker
    finally:
        fake.close()


def test_tree_validates_edges_depth_limits_and_role_ids(client):
    extra = {"id": "extra1", "parent": "first", "role": "Audit"}
    body = dict(name="Audit", template="task-division", version=1)
    for added, edges in [
        ([extra], {"extra1": ["first"]}), ([], {"second": ["second"]}),
        ([extra], {"first": ["unknown"]}), ([extra], {"extra1": [None]}),
        ([extra, extra], {}), ([dict(extra, id="lead")], {}), ([dict(extra, parent="missing")], {}),
        ([extra, dict(extra, id="extra2", parent="extra1")], {}),
        ([dict(extra, id=f"extra{i}") for i in range(1, 7)], {}),
        ([dict(extra, executor="codex")], {}), ([dict(extra, role=" ")], {}),
    ]:
        data = dict(body, tree={"added": added, "dependencies": edges})
        assert client.request(PATH, data)[0] == 400
        assert client.request("/api/workflow-templates/plan", data)[0] == 400
    for limits in ({"nodes": 3}, {"depth": 2}):
        data = dict(body, tree={"added": [extra], "dependencies": {}}, limits=limits)
        assert client.request(PATH, data)[0] == 409
    assert library(client) == []


def test_custom_review_needs_manual_approval(client):
    fake = responses()
    try:
        tree = {"added": [{"id": "extra1", "parent": "lead", "role": "Check API"}], "dependencies": {}}
        from freehand import session
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        data = goal(template="code-review", version=1, tree=tree, executor="model", connection="current",
                    model="gpt-test", approval="auto", goal="Review this patch",
                    materials="diff --git a/a b/a\n@@ -1 +1 @@\n-old\n+new")
        status, task = client.request("/api/tasks", data)
        assert status == 200 and task["status"] == "pending"
        assert not fake.requests
    finally:
        fake.close()


def condition_tree(text):
    return {"added": [
        {"id": "extra1", "role": "Check", "parent": "lead", "kind": "condition", "contains": text},
        {"id": "extra2", "role": "Matched route", "parent": "lead", "gate": "extra1", "when": True},
        {"id": "extra3", "role": "Other route", "parent": "lead", "gate": "extra1", "when": False},
        {"id": "extra4", "role": "Merge", "parent": "lead", "kind": "join"},
    ], "dependencies": {"extra4": ["extra2", "extra3"]}}


def test_conditional_dispatch_and_join(client):
    for source, text, branch in [(None, "Deliver", "extra2"), ("first", "Deliver", "extra3"),
                                 ("first", "report", "extra2")]:
        tree = condition_tree(text)
        if source:
            tree["dependencies"]["extra1"] = [source]
        fake = responses(PLAN, "report", "report", "report", ACCEPT)
        try:
            task = finish(client, start(client, fake, "task-division", tree=tree, approval="full"))
            assert task["status"] == "completed", task["result"]
            events = {event["node"]: event for event in task["events"] if event["kind"] == "node"}
            assert events[branch]["status"] == "completed"
            assert events["extra3" if branch == "extra2" else "extra2"]["status"] == "skipped"
            assert json.loads(events["extra4"]["result"]["output"]) == [branch]
            assert len(fake.requests) == 5
        finally:
            fake.close()


def test_control_node_validation(client):
    for change in [{"contains": ""}, {"kind": "script"}, {"parent": "first"}]:
        tree = condition_tree("text")
        tree["added"][0].update(change)
        assert client.request(PATH, dict(name="Invalid", template="task-division", version=1, tree=tree))[0] == 400
    for key, deps in [("extra4", ["first", "first"]), ("extra1", ["extra2"])]:
        tree = condition_tree("text")
        tree["dependencies"][key] = deps
        assert client.request(PATH, dict(name="Invalid", template="task-division", version=1, tree=tree))[0] == 400


def test_failed_branch_blocks_join_until_retry(client):
    from test_workflow_recovery import approve, retry

    fake = responses(PLAN, "one", "two", " ", "retried", ACCEPT)
    try:
        failed = finish(client, start(client, fake, "task-division", approval="full",
                                      tree=condition_tree("Deliver"), limits={"parallel": 1}))
        assert failed["status"] == "failed"
        states = {evt["node"]: evt["status"] for evt in failed["events"] if evt["kind"] == "node"}
        assert states["extra2"] == "failed" and states["extra3"] == "skipped" and states["extra4"] == "blocked"
        result = approve(client, retry(client, failed))
        assert result["status"] == "completed", result["result"]
        assert len(fake.requests) == 6
        assert "retried" in str(fake.requests[-1]["input"])
    finally:
        fake.close()


def mapped_tree():
    tree = condition_tree("unused")
    rule = tree["added"][0]
    del rule["contains"]
    rule.update(inputs={"score": "extra5.score", "tags": "extra5.tags", "title": "goal"},
                expression='(score >= 80 and "draft" not in tags) or title == "override"')
    tree["added"].append({"id": "extra5", "role": "Calculate", "parent": "lead",
                          "inputs": {"amount": "first.rows.0.total", "details": "materials"},
                          "outputs": {"score": "output.report.score", "tags": "output.tags"}})
    tree["dependencies"].update(extra5=["first", "second"], extra1=["extra5"])
    return tree


def test_named_inputs_outputs_and_expression(client):
    tree = mapped_tree()
    for score, selected in [(90, "extra2"), (79, "extra3")]:
        data = json.dumps({"report": {"score": score}, "tags": ["ready"], "unused": "ignored-output"})
        fake = responses(PLAN, '{"rows":[{"total":42}]}', "unselected-input", data, "result", ACCEPT)
        try:
            task = finish(client, start(client, fake, "task-division", tree=tree, approval="full",
                                        materials="review", limits={"parallel": 1}))
            assert task["status"] == "completed", task["result"]
            states = {e["node"]: e for e in task["events"] if e["kind"] == "node"}
            assert states[selected]["status"] == "completed"
            assert json.loads(states["extra5"]["result"]["output"]) == {"score": score, "tags": ["ready"]}
            prompt = str(fake.requests[3]["input"])
            assert '"amount": 42' in prompt and '"details": "review"' in prompt and "unselected-input" not in prompt
            assert "ignored-output" not in str(fake.requests[-1]["input"])
            assert len(fake.requests) == 6
        finally:
            fake.close()


def test_missing_field_stops_consumer_before_call(client):
    fake = responses(PLAN, '{"rows":[]}', "report")
    try:
        task = finish(client, start(client, fake, "task-division", tree=mapped_tree(), approval="full",
                                    limits={"parallel": 1}))
        assert task["status"] == "failed" and len(fake.requests) == 3
        assert "first.rows.0.total" in task["result"]["error"]
    finally:
        fake.close()


def test_invalid_expressions_and_unlinked_sources_fail_before_save(client):
    for changes in [{"expression": "score()"}, {"expression": "score.__class__"}, {"expression": "missing > 0"},
                    {"expression": "score + 1"}, {"expression": "score >"}, {"inputs": {"score": "second"}},
                    {"inputs": {"bad name": "goal"}}, {"inputs": {"score": "extra5..score"}}]:
        tree = mapped_tree()
        tree["added"][0].update(changes)
        status, _ = client.request(PATH, dict(name="Invalid", template="task-division", version=1, tree=tree))
        assert status == 400
    assert library(client) == []


def test_expression_operators_and_type_errors():
    import pytest
    from freehand.workflow_mapping import TaskError, evaluate

    values = {"tags": ["urgent"], "active": True, "score": 84, "state": "pending"}
    assert evaluate('not ("draft" in tags) and (0 < score <= 90 or state == "ok")', values)
    assert evaluate('state in ["done", "pending"] and active == true', values)
    assert not evaluate('not active and score < "invalid"', values)
    for expr in ('score < "invalid"', 'active == 1', 'score', '123', 'state.startswith("abc")'):
        with pytest.raises(TaskError):
            evaluate(expr, values)


def test_output_projection_failure_blocks_downstream_nodes(client):
    fake = responses(PLAN, '{"rows":[{"total":42}]}', "other", '{"unexpected":true}')
    try:
        task = finish(client, start(client, fake, "task-division", tree=mapped_tree(), approval="full",
                                    limits={"parallel": 1}))
        assert task["status"] == "failed" and len(fake.requests) == 4
        assert "output.report.score" in task["result"]["error"]
        assert not any("unexpected" in str(event) for event in task["events"] if event["kind"] == "node")
    finally:
        fake.close()
