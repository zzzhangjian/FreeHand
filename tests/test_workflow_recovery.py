"""Restart, approval and checkpoint reuse with offline executors."""
import os
from pathlib import Path

import test_server
from freehand import workflows
from test_workflow_delivery import ACCEPT, BUILD, PASS, PATCH, PLAN, finish, repo, start
from test_workflow_m3 import PLAN as DIVISION, responses

client = test_server.client


def approve(client, task):
    body = dict(decision="approve", scope=task["events"][0]["scope"])
    status, result = client.request("/api/tasks/" + task["id"] + "/approval", body)
    assert status == 200, result
    return finish(client, result)


def retry(client, task):
    path = "/api/tasks/" + task["id"] + "/retry"
    status, pending = client.request(path, {})
    assert status == 200 and pending["approval"] == "ask" and pending["status"] == "pending", pending
    assert client.request(path, {})[1]["id"] == pending["id"]
    return pending


def test_branch_retry_after_service_restart(client):
    fake = responses(DIVISION, "good evidence", " ", "replacement", ACCEPT)
    try:
        task = finish(client, start(client, fake, "task-division", approval="full", limits={"parallel": 1}))
        assert task["status"] == "failed"
        client.hub.tasks = workflows.Tasks()
        pending = retry(client, task)
        assert len(fake.requests) == 3 and pending["reused"] == ["first"]
        result = approve(client, pending)
        assert result["status"] == "completed", result["result"]
        assert len(fake.requests) == 5
        assert "good evidence" in str(fake.requests[-1]) and "replacement" in str(fake.requests[-1])
        assert [h["status"] for h in result["history"]] == ["failed", "completed"]
        assert finish(client, task)["status"] == "failed"
        assert client.request("/api/tasks/" + pending["id"] + "/retry", {})[0] == 409
    finally:
        fake.close()


def test_delivery_retry_restores_isolated_patch(client):
    project = repo(client)
    fake = responses(PLAN, "spec", BUILD, PATCH, "not a verdict", PASS, "tested", PASS, ACCEPT)
    try:
        task = finish(client, start(client, fake, "feature-delivery", approval="full"))
        assert task["status"] == "failed"
        pending = retry(client, task)
        assert set(pending["reused"]) == {"implement", "requirements"}
        result = approve(client, pending)
        assert result["status"] == "completed", result["result"]
        assert len(fake.requests) == 9
        for run in (task, result):
            event = next(e for e in run["events"] if e.get("node") == "implement"
                         and e.get("status") == "completed")
            workspace = Path(event["result"]["artifact"]["workspace"])
            assert run["id"] in workspace.parts
            assert (workspace / "sample.txt").read_text() == "candidate\n"
        assert (project / "sample.txt").read_text() == "local edits\n"
    finally:
        fake.close()


def test_unconfirmed_work_never_replays_on_read(client, monkeypatch):
    fake = responses(DIVISION, "good evidence", " ", "recovered", ACCEPT)
    try:
        task = finish(client, start(client, fake, "task-division", approval="full", limits={"parallel": 1}))
        tid = task["id"]
        path = "/api/tasks/" + tid
        with client.hub.tasks.connect() as db:
            db.execute("UPDATE tasks SET status='running', result='{}' WHERE id=?", (tid,))
            client.hub.tasks.event(db, tid, "call", {"node": "second", "phase": "review"})
        client.hub.tasks = workflows.Tasks()
        assert client.request(path)[1]["status"] == "unconfirmed"
        assert client.request(path + "/reconcile", {"checked": True})[0] == 409
        monkeypatch.setattr(workflows.workflow_recovery, "owner_gone", lambda pid: pid == os.getpid())
        details = client.request(path)[1]
        assert details["recovery"]["can_reconcile"] and "second" in details["recovery"]["outstanding"]
        assert client.request(path + "/retry", {})[0] == 409
        assert client.request(path + "/reconcile", {})[0] == 409
        assert client.request(path + "/reconcile", {"checked": True})[1]["status"] == "failed"
        pending = retry(client, task)
        assert len(fake.requests) == 3
        assert approve(client, pending)["status"] == "completed"
    finally:
        fake.close()


def test_final_receipt_survives_restart_without_reexecution(client, monkeypatch):
    fake = responses(DIVISION, "a", "b", ACCEPT)
    try:
        task = finish(client, start(client, fake, "task-division", approval="full"))
        tid = task["id"]
        with client.hub.tasks.connect() as db:
            db.execute("UPDATE tasks SET status='running',result='{}' WHERE id=?", (tid,))
            client.hub.tasks.event(db, tid, "process", {"pid": 12345, "route": "first"})
        client.hub.tasks = workflows.Tasks()
        path = "/api/tasks/" + tid
        monkeypatch.setattr(workflows.workflow_recovery, "owner_gone", lambda pid: pid != 12345)
        assert client.request(path)[1]["recovery"]["active"] == ["first"]
        assert client.request(path + "/reconcile", {"checked": True})[0] == 409
        monkeypatch.setattr(workflows.workflow_recovery, "owner_gone", lambda pid: True)
        status, result = client.request(path + "/reconcile", {"checked": True})
        assert status == 200 and result["status"] == "completed"
        assert result["result"]["output"] == "final result" and len(fake.requests) == 4
        assert client.request(path + "/reconcile", {"checked": True})[0] == 409
    finally:
        fake.close()


def test_rejected_patch_retries_implementation_and_verification(client):
    from test_workflow_delivery import FAIL

    repo(client)
    fake = responses(PLAN, "spec", BUILD, PATCH, FAIL, "build", PASS, ACCEPT,
                     BUILD, PATCH.replace("candidate", "fixed"), PASS, "new build", PASS, ACCEPT)
    try:
        task = finish(client, start(client, fake, "feature-delivery", approval="full", limits={"revisions": 0}))
        assert task["status"] == "failed"
        pending = retry(client, task)
        assert pending["reused"] == ["requirements"]
        result = approve(client, pending)
        assert result["status"] == "completed" and len(fake.requests) == 14
        assert "+fixed" in str(fake.requests[-1]["input"])
    finally:
        fake.close()


def test_retry_delegated_child_preserves_successful_sibling(client):
    from test_workflow_delivery import DELEGATE

    fake = responses(DIVISION, DELEGATE, "comparison", " ", "verified", "accepted", ACCEPT)
    try:
        task = finish(client, start(client, fake, "task-division", approval="full",
                                    delegates=["first"], limits={"parallel": 1}))
        assert task["status"] == "failed"
        result = approve(client, retry(client, task))
        assert result["status"] == "completed", result["result"]
        assert result["reused"] == ["second"] and len(result["children"]) == 1
        assert "verified" in str(fake.requests[5]["input"])
        assert len(fake.requests) == 7
    finally:
        fake.close()


def test_retry_preserves_restrictions_and_rechecks_approval(client):
    from repl_driver import wait_until

    fake = responses(DIVISION, "good evidence", " ", "replacement", ACCEPT)
    try:
        task = finish(client, start(client, fake, "task-division", approval="full",
                                    delegates=["first"], limits={"parallel": 1}))
        with client.hub.tasks.connect() as db:
            client.hub.tasks.event(db, task["id"], "plan_change", dict(
                actor="permissions", version=1, level="ask", fallback=False, delegation=False))
        pending = retry(client, task)
        assert not pending.get("delegates")
        client.hub.tasks = workflows.Tasks()
        path = "/api/tasks/" + pending["id"]
        body = dict(decision="approve", scope=pending["events"][0]["scope"])
        assert client.request(path + "/approval", body)[0] == 200
        for index, role in enumerate(["second", "lead"]):
            def requests():
                return [e for e in client.request(path)[1]["events"] if e.get("actor") == "request"]
            wait_until(lambda: len(requests()) > index)
            event = requests()[index]
            assert event["node"] == role and len(fake.requests) == 3 + index
            grant = {"version": event["version"], "allow": event["request"]}
            assert client.request(path + "/permissions", grant)[0] == 200
        assert finish(client, pending)["status"] == "completed"
    finally:
        fake.close()


def test_service_process_exits_between_action_and_receipt(client):
    import subprocess
    import sys
    import uuid
    from freehand import session

    fake = responses(DIVISION, "good evidence", "unexpected reply")
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        tid = str(uuid.uuid4())
        marker = client.hub.cwd / "action.txt"
        script = """
import os, sys, time
from pathlib import Path
from freehand.workflows import Tasks
from freehand.workflow_review import PlanRun

original = PlanRun.run_node
def interrupted(self, key, *args, **kwargs):
    if key == "second":
        self.on_call(key, "lead", "review")
        with Path("action.txt").open("a") as stream:
            stream.write("committed")
        os._exit(37)
    return original(self, key, *args, **kwargs)
PlanRun.run_node = interrupted
service = Tasks()
service.start(Path.cwd(), dict(id=sys.argv[1], template="task-division", version=1, executor="model",
              connection="current", model="lead", goal="Check recovery", approval="full", limits={"parallel":1}))
while service.running:
    time.sleep(.1)
"""
        env = {**os.environ, "PYTHONPATH": str(Path(workflows.__file__).resolve().parents[1]),
               "FREEHAND_HOME": str(client.hub.tasks.path.parent)}
        process = subprocess.run([sys.executable, "-c", script, tid], cwd=client.hub.cwd, timeout=20, env=env)
        assert process.returncode == 37
        client.hub.tasks = workflows.Tasks()
        path = "/api/tasks/" + tid
        for _ in range(2):
            task = client.request(path)[1]
            assert task["status"] == "unconfirmed" and task["recovery"]["can_reconcile"]
            assert task["recovery"]["outstanding"] == {"second": "review"}
            assert client.request(path + "/retry", {})[0] == 409
        assert marker.read_text() == "committed" and len(fake.requests) == 2
    finally:
        fake.close()


def test_draft_retry_distinguishes_revision_role_from_rework(client):
    plan = '{"draft":"write","review":"critique","revise":"correct","verify":"check"}'
    fake = responses(plan, "draft", "review", " ", "corrected", PASS, ACCEPT)
    try:
        task = finish(client, start(client, fake, "draft-review", approval="full", limits={"parallel": 1}))
        pending = retry(client, task)
        assert set(pending["reused"]) == {"draft", "review"}
        assert approve(client, pending)["status"] == "completed"
        assert len(fake.requests) == 7
    finally:
        fake.close()
