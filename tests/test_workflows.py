"""Single-layer task lifecycle and provider requests, using offline services."""
from pathlib import Path
import threading
import json
import sys
from uuid import uuid4
from urllib.parse import urlencode

import pytest

from fake_providers import FakeChat
from fakes import FakeResponses, call, say
from freehand import session, workflow_executors, workflows
from repl_driver import wait_until
import test_server

client = test_server.client


def goal(**kwargs):
    return {"id": str(uuid4()), "goal": "Review this sample change", "executor": "demo", **kwargs}


def test_submit_replay_stop_and_background_busy(client):
    body = goal(cwd=str(client.hub.cwd))
    path = f"/api/tasks/{body['id']}"
    status, first = client.request("/api/tasks", body)
    assert status == 200 and first["depth"] == 1 and first["status"] == "running"
    assert client.request("/api/tasks", body)[1]["id"] == first["id"]
    assert client.request("/api/tasks", {**body, "goal": "Different goal"})[0] == 409
    assert client.request("/api/ping")[1]["busy"]
    assert client.request("/api/ping?update=1")[1]["update_blocked"] == "work"
    client.hub.on_shutdown = lambda: pytest.fail("The service shut down while a task was running")
    assert client.request("/api/shutdown", {"only_if_idle": True})[0] == 409
    assert client.request(path + "/stop", {})[0] == 200
    wait_until(lambda: client.request(path)[1]["status"] == "stopped")
    events = client.request(path)[1]["events"]
    assert [event["status"] for event in events if event["kind"] == "status"] == ["running", "stopping", "stopped"]
    assert client.request(path + "?after=" + str(events[-2]["seq"]))[1]["events"] == events[-1:]
    assert not client.request("/api/ping")[1]["busy"]
    assert client.request(path + "/stop", {})[1]["status"] == "stopped"
    assert client.request("/api/tasks", {"depth": 2, **goal()})[0] == 409
    assert client.request("/api/tasks", goal(), token=False)[0] == 403


def test_project_index_and_source_conversation(client, tmp_path):
    folder = tmp_path / "independent"
    folder.mkdir()
    session.set_trust(folder, False)
    sid = client.request("/api/sessions", {"cwd": str(folder)})[1]["id"]
    body = goal(cwd=str(folder), source=sid)
    assert client.request("/api/tasks", {**body, "cwd": str(client.hub.cwd)})[0] == 409
    assert client.request("/api/tasks", body)[0] == 200
    groups = client.request("/api/state")[1]["task_groups"]
    assert groups[str(folder)]["active"] == 1
    assert groups[str(folder)]["items"][0]["source"] == sid
    assert client.request(f"/api/tasks?cwd={folder}&source={sid}")[1]["items"][0]["id"] == body["id"]
    assert client.request("/api/tasks")[1]["items"] == []
    path = f"/api/tasks/{body['id']}"
    wait_until(lambda: client.request(path)[1]["status"] == "completed")
    assert workflows.Tasks().detail(body["id"])["result"]["output"].startswith("Sample review")
    assert client.request("/api/state")[1]["task_groups"][str(folder)]["items"][0]["review_since"]
    assert client.request(path + "/review", {}, token=False)[0] == 403
    assert client.request(path + "/review", {})[0] == 200
    assert client.request(path + "/review", {})[0] == 200
    assert client.request(path)[1]["review_since"] is None


def test_task_pages_filter_before_slicing_and_keep_active_tasks_visible(client, tmp_path):
    tasks = client.hub.tasks
    project = str(client.hub.cwd)
    other = tmp_path / "another-project"
    other.mkdir()
    with tasks.connect() as db:
        db.executemany("""INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, '{}', '{}')""", [
            (f"00000000-0000-0000-0000-{i:012d}", project, 10, "completed", tasks.owner, "Straße", "source")
            for i in range(60)
        ])
        db.executemany("""INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, '{}', '{}')""", [
            (f"00000000-0000-0000-0001-{i:012d}", project, 20, "completed", tasks.owner, "Other", "source")
            for i in range(60)
        ])
        old_id, active_id, other_id = (str(uuid4()) for _ in range(3))
        db.executemany("""INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, '{}', '{}')""", [
            (old_id, project, 0, "running", "old-service", "Straße", "source"),
            (active_id, project, 1, "stopping", tasks.owner, "Straße", "different-source"),
            (other_id, str(other), 99, "running", tasks.owner, "Straße", "source"),
        ])

    def page(**params):
        return client.request("/api/tasks?" + urlencode({"cwd": project, "q": "STRASSE", "source": "source", **params}))

    status, first = page()
    assert status == 200 and len(first["items"]) == 60
    expected = [f"00000000-0000-0000-0000-{i:012d}" for i in reversed(range(60))]
    assert [task["id"] for task in first["items"]] == expected
    assert first["next_before"] == expected[-1]
    assert page(offset=60)[1]["items"][0]["id"] == old_id

    with tasks.connect() as db:
        db.execute("""INSERT INTO tasks VALUES (?, ?, 30, 'completed', ?, 'Straße', 'source', '{}', '{}')""",
                   (str(uuid4()), project, tasks.owner))

    status, last = page(before=first["next_before"])
    assert status == 200 and last["next_before"] is None
    assert [(task["id"], task["status"]) for task in last["items"]] == [(old_id, "unconfirmed")]
    assert page(before="invalid")[0] == 400
    groups = client.request("/api/state")[1]["task_groups"]
    summary = groups[project]
    assert summary["count"] == 123 and summary["active"] == 1
    assert len(summary["items"]) == 61 and summary["items"][-1]["id"] == active_id
    assert groups[str(other)]["active"] == 1 and groups[str(other)]["items"][0]["id"] == other_id


@pytest.mark.parametrize("service", ["openai", "gemini", "deepseek", "zhipu", "kimi"])
def test_model_only_uses_the_selected_connection_without_tools(client, service):
    preset = session.SERVICES[service]
    fake = FakeResponses([[say("A verified result")]]) if service == "openai" else FakeChat(
        [{"content": "A verified result"}])
    config = {"provider": preset["provider"], "api_base": fake.url + "/v1", "auth": "none",
              "model": preset.get("model") or "gpt-test"}
    session.write_settings({"connections": {"review": {"config": config, "name": "Review"},
                                            "default": {"config": {"model": "other"}, "name": "Other"}},
                            "active_connection": "default", "model": "other"})
    before = session.settings_path().read_bytes()
    body = goal(executor="model", connection="review", model=config["model"], no_project=True,
                materials="Only the selected excerpt.")
    try:
        status, task = client.request("/api/tasks", body)
        assert status == 200, task
        path = f"/api/tasks/{body['id']}"
        wait_until(lambda: client.request(path)[1]["status"] != "running")
        task = client.request(path)[1]
        assert task["status"] == "completed", task
        assert task["result"]["output"] == "A verified result"
        assert len(fake.requests) == 1
        wire = fake.requests[0]
        assert wire["model"] == config["model"] and wire["tools"] == []
        items = wire.get("input") or wire["messages"]
        assert [item["role"] for item in items if item["role"] != "system"] == ["user"]
        user_item = items[-1]
        content = user_item["content"]
        if isinstance(content, list):
            content = content[0]["text"]
        assert content == body["goal"] + "\n\nMaterials:\n" + body["materials"]
        assert task["materials"] == body["materials"]
        assert client.request("/api/tasks", {**body, "materials": "x" * 32_000})[0] == 400
        assert session.settings_path().read_bytes() == before
    finally:
        fake.close()


def test_model_tool_request_is_never_executed(client, tmp_path):
    marker = tmp_path / "should-not-exist"
    fake = FakeResponses([[call("bash", 1, command=f"touch {marker}"), say("tool requested")]])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        task = goal(executor="model", connection="current", model="gpt-test")
        assert client.request("/api/tasks", task)[0] == 200
        path = f"/api/tasks/{task['id']}"
        wait_until(lambda: client.request(path)[1]["status"] == "failed")
        assert "tools disabled" in client.request(path)[1]["result"]["error"]
        assert len(fake.requests) == 1
        assert not marker.exists()
    finally:
        fake.close()


def test_stop_interrupts_a_model_request_waiting_for_headers(client):
    waiting, release = threading.Event(), threading.Event()

    def respond(_):
        waiting.set()
        release.wait(10)
        return [say("Late reply")]

    fake = FakeResponses([respond])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        task = goal(executor="model", connection="current", model="gpt-test")
        assert client.request("/api/tasks", task)[0] == 200
        assert waiting.wait(5)
        path = f"/api/tasks/{task['id']}"
        assert workflows.Tasks().detail(task["id"])["status"] == "unconfirmed"
        assert client.request(path + "/stop", {})[0] == 200
        wait_until(lambda: client.request(path)[1]["status"] == "stopped", timeout=5)
        assert not client.request(path)[1]["result"]
    finally:
        release.set()
        fake.close()


def test_discovery_reports_only_verified_version_and_missing_tools(client, monkeypatch):
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "/installed/pi" if name == "pi" else None)
    called = []

    def version(args, **kwargs):
        called.append((args, kwargs["cwd"]))
        output = b"Pi 1.2.3\n" if args[-1] == "--version" else b"--mode --print"
        return workflows.subprocess.CompletedProcess(args, 0, stdout=output)

    monkeypatch.setattr(workflows.subprocess, "run", version)
    items = client.request("/api/task-executors/probe", {})[1]["tools"]
    pi = next(tool for tool in items if tool["id"] == "pi")
    assert pi["version"] == "1.2.3" and pi["execution"] == "read_only"
    assert pi["noninteractive"]
    assert pi["credentials"] == "select_model"
    assert all(tool["status"] == "missing" for tool in items if tool["id"] != "pi")
    assert called == [(["/installed/pi", "--version"], Path.home()), (["/installed/pi", "--help"], Path.home())]


def test_external_probe_reports_only_credential_status(client, monkeypatch):
    monkeypatch.setattr(workflows, "agent_binary", lambda name: f"/installed/{name}")
    outputs = {
        "codex": (("login", "status"), 0, b"Logged in using a private diagnostic"),
        "claude": (("auth", "status", "--json"), 1, b'{"loggedIn": false, "email": "private diagnostic"}'),
        "pi": (("auth", "check", "--model", "fixture/model", "--json", "--no-refresh"), 0,
               b'{"status": "ready", "provider": "private diagnostic"}'),
        "opencode": (("auth", "list", "--pure"), 0, b"0 credentials\n1 environment variable\nprivate diagnostic"),
    }

    def run(args, **kwargs):
        name = Path(args[0]).name
        if args[-1] == "--version":
            return workflows.subprocess.CompletedProcess(args, 0, stdout=b"1.19.6")
        if args[-1] == "--help":
            flags = " ".join(workflows.TOOLS[name][1]) + " pi auth <command>"
            if name == "opencode":
                return workflows.subprocess.CompletedProcess(args, 0, stdout=b"", stderr=flags.encode())
            return workflows.subprocess.CompletedProcess(args, 0, stdout=flags.encode())
        arguments, code, stdout = outputs[name]
        assert tuple(args[1:]) == arguments
        if name == "opencode":
            assert kwargs["env"]["OPENCODE_DISABLE_MODELS_FETCH"] == "1"
        return workflows.subprocess.CompletedProcess(args, code, stdout=stdout)

    monkeypatch.setattr(workflows.subprocess, "run", run)
    status, data = client.request("/api/task-executors/probe", {"pi_model": "fixture/model"})
    assert status == 200 and "private diagnostic" not in str(data)
    tools = {tool["id"]: tool for tool in data["tools"]}
    assert {name: item["credentials"] for name, item in tools.items()} == {
        "codex": "configured", "claude": "not_configured", "pi": "configured", "opencode": "configured",
    }
    assert tools["pi"]["credential_model"] == "fixture/model"
    assert all(tool["execution"] == "read_only" for tool in tools.values())
    assert client.request("/api/task-executors/probe", {"pi_model": " --credentials"})[0] == 400


@pytest.mark.skipif(not workflow_executors.freehand_available(), reason="macOS shell sandbox is unavailable")
def test_freehand_tool_task_reads_project_and_shell_cannot_write(client):
    root = client.hub.cwd
    (root / "review.txt").write_text("Offline fixture content\n")
    marker = root / "must-not-write.txt"
    fake = FakeResponses([[call("bash", 1, command="cat review.txt; touch must-not-write.txt")],
                          [say("Reviewed the sample")]])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none"})
        body = goal(executor="freehand", connection="current", model="gpt-test", cwd=str(root))
        status, task = client.request("/api/tasks", body)
        assert status == 200, task
        path = f"/api/tasks/{body['id']}"
        wait_until(lambda: client.request(path)[1]["status"] != "running")
        task = client.request(path)[1]
        assert task["status"] == "completed", task
        assert task["result"]["output"] == "Reviewed the sample"
        assert task["result"]["executor_session"]
        assert "Offline fixture content" in str(fake.requests[-1]["input"])
        assert "Operation not permitted" in str(fake.requests[-1]["input"])
        assert not marker.exists()
        assert [event["started"] for event in task["events"] if event["kind"] == "tool"] == [True, False]
    finally:
        fake.close()


def fake_cli(monkeypatch, tmp_path, script):
    entry = tmp_path / "agent_fixture.py"
    entry.write_text(script, encoding="utf-8")
    monkeypatch.setattr(workflow_executors, "agent_binary", lambda _: sys.executable)
    monkeypatch.setattr(workflow_executors, "cli_args", lambda name, model: [str(entry), name, model or "default"])
    run = workflow_executors.subprocess.run

    def fixture_version(args, **kwargs):
        if args == [sys.executable, "--version"]:
            return workflow_executors.subprocess.CompletedProcess(args, 0, stdout=b"1.19.6\n")
        return run(args, **kwargs)

    monkeypatch.setattr(workflow_executors.subprocess, "run", fixture_version)


@pytest.mark.parametrize("executor", workflow_executors.EXTERNAL)
def test_external_executor_reads_stdout_and_stores_only_selected_fields(client, tmp_path, monkeypatch, executor):
    pi_message = {"role": "assistant", "content": [{"type": "text", "text": "Reviewed"}],
                  "model": "sandbox-model", "stopReason": "stop", "usage": {"input": 3, "output": 2}}
    fixtures = {
        "codex": [{"type": "thread.started", "thread_id": "fake-thread"},
                  {"type": "item.started", "item": {"type": "command_execution", "command": "private diagnostic"}},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": "Reviewed"}},
                  {"type": "turn.completed", "usage": {"input_tokens": 3, "output_tokens": 2}}],
        "claude": [{"type": "stream_event", "event": {"type": "content_block_start",
                    "content_block": {"type": "tool_use", "name": "Read"}}},
                   {"type": "assistant", "message": {"model": "sandbox-model"}},
                   {"type": "result", "subtype": "success", "result": "Reviewed", "session_id": "fake-thread",
                    "usage": {"input_tokens": 3, "output_tokens": 2}}],
        "pi": [{"type": "tool_execution_start", "toolName": "read"}, {"type": "agent_end", "messages": [pi_message]}],
        "opencode": [
            {"type": "step_start", "sessionID": "fake-thread"},
            {"type": "text", "part": {"text": "Reading"}},
            {"type": "tool_use", "part": {"tool": "read", "state": {"output": "private diagnostic"}}},
            {"type": "step_finish", "part": {"reason": "tool-calls", "tokens": {"input": 2, "output": 1},
                                            "cost": 0.25}},
            {"type": "step_start", "sessionID": "fake-thread"},
            {"type": "text", "part": {"text": "Reviewed"}},
            {"type": "step_finish", "part": {"reason": "stop", "tokens": {"input": 1, "output": 1}, "cost": 0.5}},
        ],
    }
    project = str(client.hub.cwd.resolve())
    check_write = executor != "codex" and workflow_executors.freehand_available()
    fake_cli(monkeypatch, tmp_path, f"""
import json, os, sys
from pathlib import Path
assert sys.argv[2] == 'chosen-model'
assert sys.stdin.read() == '- Review the sample change'
assert os.getcwd() == {project!r}
if sys.argv[1] == 'opencode':
    assert os.environ["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
    assert os.environ["PWD"] == {project!r}
    assert json.loads(os.environ["OPENCODE_PERMISSION"]) == {{
        "*": "deny", "read": "allow", "glob": "allow", "grep": "allow", "list": "allow"
    }}
if {check_write!r}:
    try:
        Path("must-not-write.txt").write_text("fixture")
    except PermissionError:
        pass
    else:
        raise AssertionError("the task changed its project")
print('unexpected raw diagnostic')
for event in json.loads({json.dumps(fixtures)!r})[sys.argv[1]]:
    print(json.dumps(event), flush=True)
print('private diagnostic', file=sys.stderr)
""")
    body = goal(executor=executor, model="chosen-model", goal="- Review the sample change", cwd=project)
    status, task = client.request("/api/tasks", body)
    assert status == 200, task
    path = f"/api/tasks/{body['id']}"
    wait_until(lambda: client.request(path)[1]["status"] != "running")
    task = client.request(path)[1]
    assert task["status"] == "completed", task
    assert task["result"]["output"] == "Reviewed"
    assert task["result"]["usage"] == {"input_tokens": 3, "output_tokens": 2}
    assert any(event["kind"] == "tool" for event in task["events"])
    if executor == "opencode":
        assert task["result"]["cost_usd"] == 0.75 and task["result"]["executor_session"] == "fake-thread"
    assert "diagnostic" not in str(task)
    assert not (client.hub.cwd / "must-not-write.txt").exists()


def test_stopping_external_process_interrupts_wait_for_output(client, tmp_path, monkeypatch):
    fake_cli(monkeypatch, tmp_path, """
import json, time
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Started"}}), flush=True)
time.sleep(30)
""")
    body = goal(executor="codex", no_project=True)
    assert client.request("/api/tasks", body)[0] == 200
    path = f"/api/tasks/{body['id']}"
    wait_until(lambda: any(e["kind"] == "text" for e in client.request(path)[1]["events"]))
    assert client.request(path + "/stop", {})[0] == 200
    wait_until(lambda: client.request(path)[1]["status"] == "stopped", timeout=5)
    assert not client.request("/api/ping")[1]["busy"]


@pytest.mark.parametrize(("http_status", "reason"), [
    (400, "model supported"),
    (401, "authenticate"),
    (403, "permissions"),
    (429, "rate-limited"),
])
def test_opencode_sanitizes_provider_failures(client, tmp_path, monkeypatch, http_status, reason):
    event = {"type": "error", "error": {"name": "APIError", "data": {
        "statusCode": http_status, "message": "The 'fixture' model is not supported. private diagnostic",
    }}}
    fake_cli(monkeypatch, tmp_path, f"print({json.dumps(event)!r})\nraise SystemExit(1)\n")
    body = goal(executor="opencode", model="fixture/model", no_project=True)
    assert client.request("/api/tasks", body)[0] == 200
    path = f"/api/tasks/{body['id']}"
    wait_until(lambda: client.request(path)[1]["status"] == "failed")
    task = client.request(path)[1]
    assert reason in task["result"]["error"]
    assert "private diagnostic" not in str(task)


def test_cli_launch_pins_read_only_options():
    codex = workflow_executors.cli_args("codex", None)
    claude = workflow_executors.cli_args("claude", None)
    pi = workflow_executors.cli_args("pi", None)
    opencode = workflow_executors.cli_args("opencode", "fixture/model")
    assert "--sandbox" in codex and "read-only" in codex
    assert "never" in codex and "mcp_servers={}" in codex and "multi_agent" in codex
    assert "--restricted" in claude and "--strict-mcp-config" in claude and "Read,Glob,Grep" in claude
    assert "--no-extensions" in pi and "--no-mcp" in pi and "read,grep,find,ls" in pi
    assert opencode == ["run", "--pure", "--format", "json", "--agent", "build", "--title", "WorkFreeHand task",
                        "--model", "fixture/model"]


def test_opencode_incompatible_version_disables_probe_and_run(client, monkeypatch):
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "/installed/opencode" if name == "opencode" else None)
    monkeypatch.setattr(workflow_executors, "agent_binary", workflows.agent_binary)
    called = []

    def version(args, **kwargs):
        called.append(args)
        return workflows.subprocess.CompletedProcess(args, 0, stdout=b"2.7.0\n")

    monkeypatch.setattr(workflows.subprocess, "run", version)
    monkeypatch.setattr(workflow_executors.osutil, "popen", lambda *_args, **_kwargs: pytest.fail("Unexpected launch"))
    tools = client.request("/api/task-executors/probe", {})[1]["tools"]
    opencode = next(tool for tool in tools if tool["id"] == "opencode")
    assert opencode["version"] == "2.7.0" and opencode["status"] == "unsupported"
    assert opencode["execution"] == "unavailable"
    body = goal(executor="opencode", no_project=True)
    assert client.request("/api/tasks", body)[0] == 200
    path = f"/api/tasks/{body['id']}"
    wait_until(lambda: client.request(path)[1]["status"] == "failed")
    assert "version 1.19.6 or later" in client.request(path)[1]["result"]["error"]
    assert called == [["/installed/opencode", "--version"]] * 2


@pytest.mark.parametrize("executor", workflow_executors.EXTERNAL)
def test_native_session_and_persistent_cards(client, tmp_path, monkeypatch, executor):
    original = workflow_executors.cli_args
    sid = str(uuid4()) if executor != "opencode" else "ses_local123"
    fake_cli(monkeypatch, tmp_path, f"""
import json, os, sys
name, sid = {executor!r}, {sid!r}
args = sys.argv[1:]
prompt = sys.stdin.read()
assert prompt in ("first", "next")
again = prompt == "next"
if name == "codex":
    assert "--ephemeral" not in args and "read-only" in args
    assert (args[-3:] == ["resume", sid, "-"]) == again
    events = [dict(type="thread.started", thread_id=sid),
              dict(type="item.completed", item=dict(type="agent_message", text="ok")),
              dict(type="turn.completed", usage={{}})]
elif name == "claude":
    assert "--no-session-persistence" not in args and "--restricted" in args
    assert (args[-2:] == ["--resume", sid]) == again
    events = [dict(type="result", subtype="success", result="ok", session_id=sid)]
elif name == "pi":
    assert "--no-session" not in args and "--offline" in args
    assert args[-2] == ("--session" if again else "--session-id")
    assert args[-3].endswith(args[-1])
    msg = dict(role="assistant", content=[dict(type="text", text="ok")], stopReason="stop")
    events = [dict(type="agent_end", messages=[msg])]
else:
    assert os.environ["OPENCODE_DB"].endswith("session.sqlite")
    assert (args[-2:] == ["--session", sid]) == again
    events = [dict(type="step_start", sessionID=sid), dict(type="text", part=dict(text="ok")),
              dict(type="step_finish", part=dict(reason="stop"))]
for event in events:
    print(json.dumps(event))
""")
    entry = workflow_executors.cli_args(executor, None)[0]
    monkeypatch.setattr(workflow_executors, "cli_args", lambda name, model: [entry, *original(name, model)])
    body = goal(executor=executor, native=True, inline=True, goal="first", model="fixture")
    path = "/api/tasks/" + body["id"]
    assert client.request("/api/tasks", body)[0] == 200
    wait_until(lambda: client.request(path)[1]["status"] != "running")
    assert client.request(path)[1]["status"] == "completed"
    assert client.request(path + "/card", {"expanded": False})[0] == 200
    assert workflows.Tasks().cards(client.hub.cwd, None) == [{"id": body["id"], "expanded": False}]
    assert client.request("/api/task-cards?no_project=1")[1]["cards"] == []
    reply = goal(executor=executor, native=True, native_parent=body["id"], goal="next", model="fixture")
    for override in ({"no_project": True}, {"model": "other"}, {"materials": "duplicate"}, {"native": False}):
        assert client.request("/api/tasks", {**reply, **override})[0] == 409
    assert client.request("/api/tasks", reply)[0] == 200
    assert client.request("/api/tasks", reply)[0] == 200
    assert client.request("/api/tasks", {**reply, "id": str(uuid4())})[0] == 409
    latest = "/api/tasks/" + reply["id"]
    wait_until(lambda: client.request(latest)[1]["status"] != "running")
    assert client.request(latest)[1]["status"] == "completed"
    assert client.request(path + "/card", {"expanded": None})[0] == 200
    assert client.request("/api/task-cards")[1]["cards"] == []
