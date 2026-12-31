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
