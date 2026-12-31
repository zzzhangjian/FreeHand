"""Offline M3 plan changes, permission gates and built-in graph acceptance."""
import json

import pytest

from fakes import FakeResponses, say
from repl_driver import wait_until
import test_server
from test_workflow_delivery import ACCEPT, PASS, PATCH, finish, repo, start

client = test_server.client
PLAN = '{"first":"calculate","second":"check"}'


def responses(*steps):
    return FakeResponses([[say(s)] for s in steps])


@pytest.mark.parametrize("template,roles", [
    ("sequential", "scope design"),
    ("orchestrator", "plan worker_a worker_b"),
    ("router", "classify specialist"),
    ("handoff", "intake owner"),
    ("hierarchy", "engineering analysis operations recovery"),
    ("blackboard", "board audit gaps"),
    ("event-driven", "event response"),
])
def test_classic_workflow(client, template, roles):
    assignments = {key: key for key in roles.split()}
    plans = [json.dumps(assignments)]
    if template == "hierarchy":
        plans = ['{"engineering":"tech","operations":"ops"}', '{"analysis":"dependencies"}',
                 '{"recovery":"rollback"}']
    fake = responses(*plans, *assignments, ACCEPT)
    try:
        task = finish(client, start(client, fake, template, approval="full", limits={"parallel": 1}))
        assert task["status"] == "completed", task["result"]
        assert len(fake.requests) == len(plans) + len(assignments) + 1
    finally:
        fake.close()


@pytest.mark.parametrize("template,steps", [
    ("bug-fix", ['{"reproduce":"case","cause":"primary","alternative":"other","implement":"patch","test":"same"}',
                 "case evidence", "root cause", "alternative ruled out", PATCH, PASS, ACCEPT]),
    ("research", ['{"topic_a":"cost","topic_b":"speed","verify":"sources"}',
                  "cost source", "speed source", PASS, ACCEPT]),
    ("debate", ['{"a":"fast","b":"cheap","challenge_a":"risks A","challenge_b":"risks B"}',
                "proposal A", "proposal B", "counter A", "counter B", ACCEPT]),
])
def test_new_graphs(client, template, steps):
    if template == "bug-fix":
        repo(client)
    fake = responses(*steps)
    try:
        task = finish(client, start(client, fake, template, approval="full", limits={"parallel": 1}))
        assert task["status"] == "completed", task["result"]
        assert len(fake.requests) == len(steps)
        if template == "bug-fix":
            assert "case evidence" in str(fake.requests[5]) and "+candidate" in str(fake.requests[5])
        else:
            assert steps[1] not in str(fake.requests[2]["input"])
            assert all(item in str(fake.requests[3]["input"]) for item in steps[1:3])
    finally:
        fake.close()


def test_multi_branch_rework_joins_latest_versions(client):
    redo = '{"revise":["first","second"],"feedback":"add details"}'
    fake = responses(PLAN, "old A", "old B", redo, "new A", "new B", ACCEPT)
    try:
        task = finish(client, start(client, fake, "task-division", approval="full", limits={"parallel": 1}))
        assert task["status"] == "completed", task["result"]
        assert "old A" in str(fake.requests[4]) and "old B" not in str(fake.requests[4])
        assert "old B" in str(fake.requests[5]) and "old A" not in str(fake.requests[5])
        final = str(fake.requests[-1]["input"])
        assert "new A" in final and "new B" in final and "old A" not in final and "old B" not in final
    finally:
        fake.close()


def test_batch_preserves_order_and_retries_only_missing_items(client):
    fake = responses('{"odd":"classify","even":"classify"}', '{"1":"alpha","3":null}', '{"2":"beta"}',
                     ACCEPT, '{"3":"gamma"}', ACCEPT)
    try:
        task = finish(client, start(client, fake, "batch", approval="full", materials="apple\nberry\ncherry",
                                    limits={"parallel": 1}))
        assert task["status"] == "completed", task
        assert task["result"]["output"].endswith("1. alpha\n2. beta\n3. gamma")
        retry = str(fake.requests[4]["input"])
        assert "cherry" in retry and "apple" not in retry and "berry" not in retry
    finally:
        fake.close()


def test_proposal_is_versioned_and_needs_confirmation(client):
    routes = {"first": "first", "second": "second"}
    draft = {"version": 1, "focus": json.loads(PLAN), "routes": routes}
    proposal = {"focus": {"first": "compute totals", "second": "audit totals"}, "routes": routes}
    fake = responses(PLAN, json.dumps(proposal), "one", "two", ACCEPT)
    try:
        task = start(client, fake, "task-division", approval="full", routing={"review": True})
        path = f"/api/tasks/{task['id']}"
        wait_until(lambda: any(e["kind"] == "plan_change" for e in client.request(path)[1]["events"]))
        change = {**draft, "instruction": "改成先计算总额，再核对总额"}
        status, new = client.request(path + "/revision", change)
        assert status == 200 and new == {**proposal, "version": 2}
        assert "计算总额" in str(fake.requests[1]["input"])
        assert client.request(path + "/revision", draft)[0] == 409
        assert len(fake.requests) == 2
        assert client.request(path + "/revision", new)[0] == 200
        assert finish(client, task)["status"] == "completed"
        assert "audit totals" in str(fake.requests[-1]["input"])
    finally:
        fake.close()


def test_runtime_manual_approval_and_stale_permissions(client):
    fake = responses(PLAN, "one", "two", ACCEPT)
    try:
        task = start(client, fake, "task-division", approval="full", routing={"review": True}, limits={"parallel": 1})
        path = f"/api/tasks/{task['id']}"
        events = lambda: [e for e in client.request(path)[1]["events"] if e["kind"] == "plan_change"]
        wait_until(events)
        body = {"version": 0, "level": "ask", "fallback": False, "delegation": False}
        assert client.request(path + "/permissions", body)[0] == 200
        assert client.request(path + "/permissions", body)[0] == 409
        draft = {"version": 1, "focus": json.loads(PLAN), "routes": {"first": "first", "second": "second"}}
        assert client.request(path + "/revision", draft)[0] == 200
        wait_until(lambda: events()[-1]["actor"] == "request")
        assert len(fake.requests) == 1
        grant = {"version": 1, "allow": events()[-1]["request"]}
        assert client.request(path + "/permissions", grant)[0] == 200
        assert client.request(path + "/permissions", grant)[0] == 409
        wait_until(lambda: len(fake.requests) == 2)
        assert client.request(path + "/permissions", {**body, "version": 1, "level": "full"})[0] == 200
        assert finish(client, task)["status"] == "completed"
    finally:
        fake.close()
