"""Offline checks for project edits proposed by read-only agents."""
import json

import pytest

from freehand import session, workflow_edits as edits
from freehand.workflow_executors import TaskError
from repl_driver import wait_until
import test_server
from test_workflows import fake_cli, goal

client = test_server.client
pytestmark = pytest.mark.skipif(not edits.SUPPORTED, reason="requires directory descriptors")


def proposal(path="sample.txt", old="before", new="after"):
    return {"path": path, "old": old, "new": new}


@pytest.mark.parametrize("path", ["../outside", "sub/../bad", ".git/config", "/etc/test", "hidden/.env", "a\\b"])
def test_invalid_paths(path):
    with pytest.raises(TaskError):
        edits.parse(json.dumps([proposal(path)]))


def test_links_and_ambiguous_edits(tmp_path):
    file = tmp_path / "sample.txt"
    file.write_text("before before")
    (tmp_path / "alias").symlink_to(file)
    (tmp_path / "dir").symlink_to(tmp_path, target_is_directory=True)
    for edit in (proposal(), proposal("alias"), proposal("dir/sample.txt"), proposal(old=""),
                 proposal(old="before before", new="")):
        with pytest.raises(TaskError):
            edits.review(tmp_path, edit)
    assert file.read_text() == "before before"


def test_review_changes(client, tmp_path, monkeypatch):
    folder = client.hub.cwd
    file = folder / "sample.txt"
    file.write_text("before")
    changes = [proposal(), proposal("created.txt", ""), proposal("rejected.txt", "")]
    fake_cli(monkeypatch, tmp_path, f"""
import json
msg = dict(role="assistant", content=[dict(type="text", text={json.dumps(changes)!r})], stopReason="stop")
print(json.dumps(dict(type="agent_end", messages=[msg])))
""")
    body = goal(executor="pi", propose_edits=True)
    route = "/api/tasks/" + body["id"]
    session.set_trust(folder, False)
    assert client.request("/api/tasks", body)[0] == 409
    session.set_trust(folder, True)
    assert client.request("/api/tasks", body)[0] == 200
    wait_until(lambda: client.request(route)[1]["status"] == "completed")

    def decide(action, token=None):
        return client.request(route + "/edits", {"action": action, "token": token})

    assert decide("apply")[0] == 409
    first, create, reject = decide("preview")[1]["files"]
    assert file.read_text() == "before"
    assert not (folder / "created.txt").exists()
    file.write_text("before plus local edit")
    assert decide("apply", first["token"])[0] == 409
    assert file.read_text() == "before plus local edit"
    assert decide("apply", create["token"])[0] == 200
    assert (folder / "created.txt").read_text() == "after"
    assert decide("reject", reject["token"])[0] == 200
    assert decide("apply", reject["token"])[0] == 409
    assert not (folder / "rejected.txt").exists()
    first, create, reject = decide("preview")[1]["files"]
    assert create["decision"] == "apply" and reject["decision"] == "reject"
    session.set_trust(folder, False)
    assert decide("apply", first["token"])[0] == 409
    session.set_trust(folder, True)
    assert decide("apply", first["token"])[0] == 200
    assert file.read_text() == "after plus local edit"
    assert decide("apply", first["token"])[0] == 409


def test_expired_review_and_read_only_task(client):
    folder = client.hub.cwd
    session.set_trust(folder, True)
    assert client.request("/api/tasks", goal(propose_edits=True))[0] == 409
    body = goal(executor="pi", propose_edits=True)
    tasks = client.hub.tasks
    with tasks.connect() as db:
        data = json.dumps(body)
        result = json.dumps({"output": json.dumps([proposal("new.txt", "")])})
        db.execute("""INSERT INTO tasks VALUES (?, ?, 1, 'completed', ?, 'Test', NULL, ?, ?)""",
                   (body["id"], str(folder), tasks.owner, data, result))
    endpoint = "/api/tasks/" + body["id"] + "/edits"
    token = client.request(endpoint, {"action": "preview"})[1]["files"][0]["token"]
    tid, path, version, created = tasks.edit_previews[token]
    tasks.edit_previews[token] = (tid, path, version, created - 601)
    assert client.request(endpoint, {"action": "apply", "token": token})[0] == 409
    assert not (folder / "new.txt").exists()
