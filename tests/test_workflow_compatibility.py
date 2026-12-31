"""Offline M4 candidate checks for storage, admission, replay and the eight built-ins."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

import pytest

from freehand import session, workflow_templates
import test_server
from test_workflow_delivery import start, finish, repo
from test_workflow_m3 import responses
from test_workflows import goal

client = test_server.client


def test_old_workspace_is_readable_and_event_cursor_survives_upgrade(client):
    tasks = client.hub.tasks
    tasks.path.parent.mkdir(exist_ok=True, parents=True)
    with sqlite3.connect(tasks.path) as db:
        db.executescript("""
            CREATE TABLE tasks(id TEXT PRIMARY KEY, project TEXT, created REAL, status TEXT, owner TEXT,
                               title TEXT, source TEXT, input TEXT, result TEXT);
            CREATE TABLE task_events(seq INTEGER PRIMARY KEY, task TEXT, kind TEXT, data TEXT);
            INSERT INTO tasks VALUES ('old','','1','completed','previous','sample',NULL,'{}','{"output":"intact"}');
            INSERT INTO task_events VALUES (1,'old','text','{"text":"retained"}');
            INSERT INTO task_events VALUES (2,'old','status','{"status":"completed"}');
            PRAGMA user_version=1;
        """)
    assert tasks.detail("old")["result"]["output"] == "intact"
    assert [e["seq"] for e in tasks.detail("old", 1)["events"]] == [2]
    assert tasks.detail("old", 2)["events"] == []
    assert tasks.sidebar()[""]["count"] == 1


@pytest.mark.parametrize("future", [True, False])
def test_incompatible_database_preserves_conversations_and_rolls_back_schema(client, future):
    tasks = client.hub.tasks
    tasks.path.parent.mkdir(exist_ok=True, parents=True)
    with sqlite3.connect(tasks.path) as db:
        db.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY, legacy TEXT)")
        db.execute("INSERT INTO tasks VALUES('original','evidence')")
        if future:
            db.execute("PRAGMA user_version = 99")
    status, overview = client.request("/api/state")
    assert status == 200 and overview["workflow_error"] and overview["task_groups"] == {}
    assert client.request("/api/tasks", goal())[0] == 409
    with sqlite3.connect(tasks.path) as db:
        assert db.execute("SELECT * FROM tasks").fetchall() == [("original", "evidence")]
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='workflow_runs'").fetchall()


def test_concurrent_identical_submissions_start_once(client):
    fake = responses("result")
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        body = goal(executor="model", connection="current", model="gpt-test", no_project=True)
        gate = threading.Barrier(4)

        def submit(_):
            gate.wait(timeout=10)
            return client.request("/api/tasks", body)

        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(submit, range(4)))
        assert all(code == 200 and item["id"] == body["id"] for code, item in replies)
        assert finish(client, body)["status"] == "completed"
        assert len(fake.requests) == 1 and client.hub.tasks.sidebar()[""]["count"] == 1
    finally:
        fake.close()


@pytest.mark.parametrize("template", [item["id"] for item in workflow_templates.catalog()])
def test_malformed_plan_never_dispatches_children(client, template):
    if template in ("feature-delivery", "bug-fix"):
        repo(client)
    fake = responses('{"unknown":"bad assignment"}')
    try:
        task = start(client, fake, template, coordinate=True, approval="full", materials="one\ntwo")
        result = finish(client, task)
        assert result["status"] == "failed" and len(fake.requests) == 1
        assert {e["node"] for e in result["events"] if e["kind"] == "call"} == {"lead"}
    finally:
        fake.close()


def test_five_branch_events_and_retries_count_as_one_project_task(client):
    from test_workflow_m3 import PLAN
    from test_workflow_recovery import retry

    fake = responses(PLAN, "ok", " ", "ok", "ok", "ok")
    try:
        added = [{"id": f"extra{i}", "role": f"Check {i}", "parent": "lead"} for i in range(1, 4)]
        task = start(client, fake, "task-division", approval="full", tree={"added": added, "dependencies": {}},
                     limits={"parallel": 1})
        task = finish(client, task)
        assert task["status"] == "failed"
        assert len({e["node"] for e in task["events"] if e["kind"] == "call" and e["node"] != "lead"}) == 5
        pending = retry(client, task)
        group = client.hub.tasks.sidebar()[task["project"]]
        assert group["count"] == 1 and group["items"][0]["id"] == pending["id"]
        assert len(pending["history"]) == 2
    finally:
        fake.close()
