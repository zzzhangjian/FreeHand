"""WorkFreeHand tasks, owned by the local service."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
from typing import Any
import uuid

from freehand import connections, session, workflow_edits, workflow_recovery, workflow_templates
from freehand.runtime import auth, providers
from freehand.runtime.agent import Agent, Cancelled
from freehand.workflow_executors import (CLI_VERSION, CommandTask, EXTERNAL, FreehandTask, LABELS, OUTPUT_LIMIT,
                                        TOOL_TIMEOUT, TaskError, agent_binary, agent_environment, command_available,
                                        freehand_available, opencode_environment, opencode_version_supported)
from freehand.workbench import WorkbenchError, read_git
from freehand.workflow_approval import audit, initial_decision, workflow_scope
from freehand.workflow_budget import limits_for
from freehand.workflow_delivery import Delivery, base_commit
from freehand.workflow_review import PlanRun
from freehand.workflow_routing import ROLES, Routing, validate_routes

ACTIVE = ("running", "stopping")
INPUT_LIMIT = 32_000
PAGE_SIZE = 60
MATERIAL_SEPARATOR = "\n\nMaterials:\n"
TOOLS = {
    "codex": (("exec", "--help"), ("--json", "--model")),
    "claude": (("--help",), ("--print", "--output-format")),
    "pi": (("--help",), ("--print", "--mode")),
    "opencode": (("run", "--help"), ("--format", "--model", "--pure", "--agent", "--title")),
}
MODEL_PROVIDERS = (providers.RESPONSES, providers.CHAT, providers.ANTHROPIC)
TASK_SUMMARY = "id, project, created, status, owner, title, source"


def review_diff(cwd: Path) -> str:
    patch = read_git(cwd, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=all",
                     "HEAD", "--", ".", timeout=10)
    if not patch:
        raise TaskError("No tracked changes to review. Paste a patch into Materials.")
    if len(patch) + len(MATERIAL_SEPARATOR) >= INPUT_LIMIT:
        raise TaskError("The patch is too large for one review. Paste a smaller patch into Materials.")
    return patch
LOGIN_COMMANDS = {
    "codex": ("login", "status"),
    "claude": ("auth", "status", "--json"),
    "opencode": ("auth", "list", "--pure"),
}


def probe_credentials(name: str, path: str, env: dict, pi_model: str) -> str:
    if name == "pi":
        if not pi_model:
            return "select_model"
        args = ("auth", "check", "--model", pi_model, "--json", "--no-refresh")
    else:
        args = LOGIN_COMMANDS[name]
    if name == "opencode":
        env = {**env, "OPENCODE_DISABLE_MODELS_FETCH": "1"}
    try:
        result = subprocess.run([path, *args], stdin=subprocess.DEVNULL, capture_output=True,
                                cwd=Path.home(), timeout=4, env=env)
        output = (result.stdout or b"")[:16_384]
        if name == "codex":
            status = output + b"\n" + (result.stderr or b"")[:4096]
            if result.returncode == 0 and re.search(rb"(?mi)^logged in\b", status):
                return "configured"
            if result.returncode == 1 and re.search(rb"(?mi)^not logged in\b", status):
                return "not_configured"
        elif name == "opencode" and result.returncode == 0:
            credentials = re.search(rb"\b(\d+) credentials\b", output)
            variables = re.search(rb"\b[1-9]\d* environment variables?\b", output)
            if variables or (credentials and int(credentials[1]) > 0):
                return "configured"
            if credentials:
                return "not_configured"
        elif name in ("pi", "claude") and result.returncode in (0, 1):
            status = json.loads(output)
            if isinstance(status, dict):
                if name == "claude" and type(status.get("loggedIn")) is bool:
                    return "configured" if status["loggedIn"] else "not_configured"
                if name == "pi":
                    if status.get("status") == "ready" and result.returncode == 0:
                        return "configured"
                    if status.get("status") == "not_ready" and result.returncode == 1:
                        return "not_configured"
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return "unverified"


def capabilities(probe: bool = False, *, pi_model: str = "") -> dict:
    settings = connections.materialize(session.read_settings())
    profiles = [{"id": cid, "name": item["name"], "model": item["config"].get("model")
                 or session.DEFAULT_MODELS.get(item["config"].get("provider") or providers.RESPONSES, ""),
                 "supported": (item["config"].get("provider") or providers.RESPONSES) in MODEL_PROVIDERS}
                for cid, item in settings["connections"].items()]
    tools = []
    for name, (help_args, flags) in TOOLS.items():
        path = agent_binary(name)
        entry = {"id": name, "path": path, "status": "detected" if path else "missing",
                 "noninteractive": None,
                 "execution": "read_only" if command_available(name, path) else "unavailable"}
        if probe and path:
            env = opencode_environment(path) if name == "opencode" else agent_environment(path)
            try:
                result = subprocess.run([path, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                                        cwd=Path.home(), timeout=4, env=env)
                version = CLI_VERSION.search(result.stdout[:4096])
                entry.update(status="version_verified" if not result.returncode and version else "probe_failed",
                             version=version[0].decode() if not result.returncode and version else None,
                             exit_code=result.returncode)
                if entry["version"] and name == "opencode" and not opencode_version_supported(version[0]):
                    entry["status"] = "unsupported"
            except (OSError, subprocess.TimeoutExpired):
                entry["status"] = "probe_failed"
            if entry["status"] == "version_verified":
                try:
                    help_result = subprocess.run([path, *help_args], stdin=subprocess.DEVNULL, capture_output=True,
                                                 cwd=Path.home(), timeout=4, env=env)
                    output = (help_result.stdout or b"")[:100_000] + b"\n" + (help_result.stderr or b"")[:100_000]
                    help_text = output.decode(errors="replace")
                    entry["noninteractive"] = not help_result.returncode and all(flag in help_text for flag in flags)
                except (OSError, subprocess.TimeoutExpired):
                    entry["noninteractive"] = False
            if entry["status"] != "version_verified" or entry["noninteractive"] is False:
                entry["execution"] = "unavailable"
            if entry["execution"] == "read_only" and entry["noninteractive"]:
                if name == "pi" and pi_model and "pi auth " not in help_text:
                    entry["credentials"] = "unverified"
                else:
                    entry["credentials"] = probe_credentials(name, path, env, pi_model)
                if name == "pi" and pi_model:
                    entry["credential_model"] = pi_model
        tools.append(entry)
    return {"connections": profiles, "active_connection": settings["active_connection"], "tools": tools,
            "freehand": freehand_available()}


class DirectModel(Agent):
    @property
    def tools(self) -> list[dict[str, Any]]:
        return []

    def sending(self, body: dict, key: str, cache_points: list[int] | None = None) -> None:
        # The task event log records text and normalized usage. Provider wire payloads may contain sensitive data.
        pass

    def _on_stream(self, kind: str, data: dict[str, Any]) -> None:
        self._check_cancel()
        if kind == "response.output_text.delta" and self.stream_listener:
            self.stream_listener(kind, data)

    def run_task(self, goal, emit, tool) -> dict:
        return run_model(self, goal, emit)


def run_model(agent: DirectModel, goal: str, emit) -> dict:
    token, kind = agent.credentials()
    if kind == "none" and agent.cfg.get("auth") == "api_key":
        raise TaskError("Connect an API key for this model in Settings.", 409)
    agent.items = [agent.provider.user([{"type": "input_text", "text": goal}])]
    agent.stream_listener = lambda _, data: emit(str(data.get("delta") or ""))
    response = agent.provider.send(agent, token, kind)
    output = response.get("output") or []
    items = providers.convert(output if isinstance(output, list) else [output],
                              agent.provider.name, providers.RESPONSES) or []
    if any(item.get("type") not in ("message", "reasoning") for item in items):
        raise TaskError("The model returned a tool request. This task leaves tools disabled.")
    answer = "".join(block.get("text", "") for item in items if item.get("type") == "message"
                     for block in item.get("content", []) if block.get("type") == "output_text")
    if not answer or response.get("refusal"):
        raise TaskError("The model did not return a text answer.")
    usage = response.get("usage")
    if usage:
        agent.account(response)
    return {"output": answer,
            "incomplete": response.get("status") == "incomplete", "actual_model": response.get("model"),
            "usage": {key: agent.meta[key] for key in ("input_tokens", "output_tokens")} if usage else None,
            "cost_usd": agent.meta["cost_usd"] if usage and agent.meta["cost_known"] else None}


def node_binding(raw):
    if not isinstance(raw, dict) or set(raw) - {"executor", "model", "connection"}:
        raise TaskError("Invalid workflow node configuration.")
    name, model, connection = raw.get("executor"), raw.get("model"), raw.get("connection")
    if name not in ("model", "freehand", *EXTERNAL):
        raise TaskError("Choose a supported workflow executor.", 409)
    models = connections.clean_models([model]) if model is not None else []
    if name in EXTERNAL:
        if connection or (models and models[0].startswith("-")):
            raise TaskError("Choose an agent model without a separate API connection.")
    elif not isinstance(connection, str) or not connection or not models:
        raise TaskError("Choose a connection and model for each node.")
    return {"executor": name, "connection": connection or None, "model": models[0] if models else None}


def command_identity(command, isolated=False):
    try:
        path = Path(command.binary).resolve(strict=True)
        stat = path.stat()
    except OSError:
        raise TaskError("Workflow agent is unavailable.", 409) from None
    args = ["PROJECT_DIR=<isolated>" if isolated and arg.startswith("PROJECT_DIR=") else arg
            for arg in command.argv]
    return [str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, args]


class Tasks:
    def __init__(self) -> None:
        self.path = auth.home() / "workflows.sqlite3"
        self.owner = uuid.uuid4().hex
        self.lock = threading.RLock()
        self.edit_previews = {}
        self.running: dict[str, tuple[threading.Event, DirectModel | FreehandTask | CommandTask | PlanRun | None]] = {}

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, 1):
                    raise TaskError("This task database requires a newer WorkFreeHand version.", 409)
                # Keep additive migrations atomic, including the indexes on legacy tables.
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_runs'").fetchone():
                    db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, created REAL NOT NULL,
                    status TEXT NOT NULL, owner TEXT NOT NULL, title TEXT NOT NULL, source TEXT,
                    input TEXT NOT NULL, result TEXT NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS workflow_runs (
                    task TEXT PRIMARY KEY, root TEXT NOT NULL, previous TEXT, pid INTEGER)""")
                db.execute("CREATE INDEX IF NOT EXISTS workflow_root ON workflow_runs(root)")
                db.execute("CREATE INDEX IF NOT EXISTS workflow_previous ON workflow_runs(previous)")
                db.execute("""CREATE TABLE IF NOT EXISTS delivery_rework (
                    previous TEXT PRIMARY KEY, task TEXT UNIQUE)""")
                db.execute("""CREATE TABLE IF NOT EXISTS edit_decisions (
                    task TEXT, path TEXT, decision TEXT, decided REAL, PRIMARY KEY(task, path))""")
                db.execute("""CREATE TABLE IF NOT EXISTS task_cards (
                    task TEXT PRIMARY KEY, expanded INTEGER NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS native_turns (
                    task TEXT PRIMARY KEY, root TEXT NOT NULL, parent TEXT UNIQUE)""")
                db.execute("""CREATE TABLE IF NOT EXISTS workflow_presets (
                    id TEXT NOT NULL, revision INTEGER NOT NULL, project TEXT NOT NULL, name TEXT NOT NULL,
                    config TEXT NOT NULL, PRIMARY KEY(id, revision))""")
                db.execute("""CREATE TABLE IF NOT EXISTS task_events (
                    seq INTEGER PRIMARY KEY, task TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS task_notifications (
                    task TEXT PRIMARY KEY, finished REAL NOT NULL)""")
                db.execute("CREATE INDEX IF NOT EXISTS task_events_seq ON task_events(task, seq)")
                db.execute("CREATE INDEX IF NOT EXISTS tasks_project_created ON tasks(project, created DESC)")
                if version == 0:
                    db.execute("PRAGMA user_version = 1")
                db.commit()
                yield db
        except sqlite3.DatabaseError as exc:
            raise TaskError("Task storage is unavailable. Check disk space and database compatibility.", 409) from exc
        finally:
            db.close()

    @staticmethod
    def event(db, tid: str, kind: str, data: dict) -> None:
        db.execute("INSERT INTO task_events(task, kind, data) VALUES (?, ?, ?)", (tid, kind, json.dumps(data)))

    def public(self, row, detail: bool = False) -> dict:
        status = row["status"]
        if status in ACTIVE and row["owner"] != self.owner:
            status = "unconfirmed"
        notification = {"review_since": row["finished"]} if "finished" in row.keys() else {}
        return {"id": row["id"], "project": row["project"] or None, "created": row["created"], **notification,
                "title": row["title"], "status": status, "source": row["source"],
                **(self.details(row) if detail else {})}

    @staticmethod
    def details(row) -> dict:
        data = json.loads(row["input"])
        if "resume" in data:
            resume = data.pop("resume")
            data["reused"] = list(resume["done"])
            data["restored_routes"] = resume["routes"]
            data["restored_focus"] = resume["focus"]
        return {**data, "depth": data.get("workflow", {}).get("max_depth", 1), "result": json.loads(row["result"])}

    def page(self, project: str | None = None, *, all_projects: bool = False, query: str = "",
             offset: int = 0, source: str = "", before: str = "") -> dict:
        if not self.path.exists():
            return {"items": [], "next_before": None}
        filters = [] if all_projects else ["project = ?"]
        args = [] if all_projects else [project or ""]
        if source:
            filters.append("source = ?")
            args.append(source)
        if query:
            filters.append("instr(workflow_casefold(title), ?) > 0")
            args.append(query.casefold())
        if before:
            filters.append("(created, id) < (SELECT created, id FROM tasks WHERE id = ?)")
            args.append(before)
        where = " AND ".join(filters) or "1"
        with self.connect() as db:
            if query:
                db.create_function("workflow_casefold", 1, str.casefold, deterministic=True)
            rows = db.execute(f"""SELECT {TASK_SUMMARY} FROM tasks WHERE {where}
                                  ORDER BY created DESC, id DESC LIMIT ? OFFSET ?""", [*args, PAGE_SIZE + 1, offset])
            items = [self.public(row) for row in rows]
        next_before = items[PAGE_SIZE - 1]["id"] if len(items) > PAGE_SIZE else None
        return {"items": items[:PAGE_SIZE], "next_before": next_before}

    def sidebar(self) -> dict:
        groups: dict[str, dict] = {}
        if not self.path.exists():
            return groups
        with self.connect() as db:
            rows = db.execute(f"""
                WITH ranked AS (
                    SELECT {TASK_SUMMARY}, (owner = ? AND status IN (?, ?)) AS live,
                           row_number() OVER (PARTITION BY project ORDER BY created DESC, id DESC) AS position,
                           count(*) OVER (PARTITION BY project) AS total
                    FROM tasks
                    WHERE NOT EXISTS (SELECT 1 FROM workflow_runs r WHERE r.previous=tasks.id)
                )
                SELECT ranked.*, n.finished FROM ranked LEFT JOIN task_notifications n ON ranked.id = n.task
                WHERE position <= ? OR live OR n.finished IS NOT NULL OR status = 'pending'
                ORDER BY created DESC, id DESC
            """, (self.owner, *ACTIVE, PAGE_SIZE))
            for row in rows:
                group = groups.setdefault(row["project"], {"items": [], "active": 0, "count": row["total"]})
                group["active"] += row["live"]
                group["items"].append(self.public(row))
        return groups

    def detail(self, tid: str, after: int = 0) -> dict:
        with self.connect() as db:
            db.execute("BEGIN")
            row = db.execute("""SELECT tasks.*, n.finished FROM tasks
                                LEFT JOIN task_notifications n ON tasks.id = n.task WHERE id = ?""", (tid,)).fetchone()
            if row is None:
                raise TaskError("Task not found.", 404)
            events = db.execute("SELECT seq, kind, data FROM task_events WHERE task = ? AND seq > ? ORDER BY seq",
                                (tid, after))
            task = self.public(row, True)
            if task["result"].get("delivery"):
                task["decisions"] = dict(db.execute("SELECT path, decision FROM edit_decisions WHERE task=?", (tid,)))
                child = db.execute("SELECT task FROM delivery_rework WHERE previous=?", (tid,)).fetchone()
                if child:
                    task["superseded_by"] = child["task"]
            run = db.execute("SELECT * FROM workflow_runs WHERE task=?", (tid,)).fetchone()
            if run:
                history = db.execute("""SELECT t.id,t.created,t.status,t.owner FROM workflow_runs r
                                        JOIN tasks t ON r.task=t.id WHERE r.root=? ORDER BY t.created,t.rowid""",
                                     (run["root"],))
                task["history"] = [{"id": item["id"], "created": item["created"],
                                    "status": "unconfirmed" if item["status"] in ACTIVE and item["owner"] != self.owner
                                    else item["status"]} for item in history]
            if task["status"] == "unconfirmed":
                task["recovery"] = workflow_recovery.inspect_run(db, tid, run)
            if task.get("delegates") or "reused" in task:
                entries = db.execute("SELECT data FROM task_events WHERE task = ? AND kind = 'delegation' ORDER BY seq",
                                     (tid,))
                task["children"] = [json.loads(entry["data"]) for entry in entries]
                if task["children"]:
                    task["depth"] = max(child["depth"] for child in task["children"])
            return {**task, "events": [
                {"seq": evt["seq"], "kind": evt["kind"], **json.loads(evt["data"])} for evt in events]}

    @staticmethod
    def saved_view(row):
        config = json.loads(row["config"])
        plan = workflow_templates.bind(config)
        plan.pop("inputs")
        return {**plan, "id": row["id"], "revision": row["revision"], "project": row["project"],
                "name": row["name"], "name_zh": row["name"], "preset": config}

    def saved_templates(self, project):
        with self.connect() as db:
            rows = db.execute("""SELECT * FROM workflow_presets p WHERE project IN ('', ?)
                AND revision = (SELECT MAX(revision) FROM workflow_presets WHERE id=p.id)
                ORDER BY rowid DESC""", (project,))
            return [self.saved_view(row) for row in rows]

    def save_template(self, body, project):
        name = body.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not name.strip().isprintable():
            raise TaskError("Enter a template name of up to 100 characters.")
        fields = body.keys() - {"name", "cwd", "limits", "tree"}
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            key, revision = uuid.uuid4().hex, 1
            if fields == {"id", "revision"}:
                if not isinstance(body["id"], str) or type(body["revision"]) is not int:
                    raise TaskError("Invalid template reference.")
                row = db.execute("""SELECT * FROM workflow_presets WHERE id=? AND project=?
                                    ORDER BY revision DESC LIMIT 1""", (body["id"], project)).fetchone()
                if not row or row["revision"] != body["revision"]:
                    raise TaskError("Template changed or unavailable. Reopen the library.", 409)
                key, revision = row["id"], row["revision"] + 1
                config = json.loads(row["config"])
            elif fields == {"task"} and isinstance(body["task"], str):
                row = db.execute("SELECT * FROM tasks WHERE id=? AND status='completed'", (body["task"],)).fetchone()
                if not row or (project and row["project"] != project):
                    raise TaskError("Choose a completed workflow in this project.", 409)
                data = json.loads(row["input"])
                plan = data.get("workflow")
                if not plan:
                    raise TaskError("Choose a completed workflow.", 409)
                # Copy references explicitly. Runs also contain private inputs and one-time authorizations.
                config = {"template": plan["id"], "version": plan["version"],
                          **node_binding({k: data.get(k) for k in ("executor", "model", "connection")})}
                if "tree" in plan:
                    config["tree"] = plan["tree"]
                config["bindings"] = {k: node_binding(v) for k, v in data.get("bindings", {}).items()
                                      if k != "lead" and k not in data.get("inherited", [])}
                policy = data.get("routing", {})
                if policy:
                    config["routing"] = {k: policy[k] for k in ("review", "locks") if k in policy}
                if plan["id"] == "code-review" and "bindings" in data:
                    config["coordinate"] = True
                if "limits" in data:
                    config["limits"] = data["limits"]
            elif fields == {"template", "version"}:
                config = {k: body[k] for k in fields}
            else:
                raise TaskError("Choose a template or completed workflow.")
            if "tree" in body:
                config["tree"] = body["tree"]
            plan = workflow_templates.bind(config)
            if "bindings" in config:
                keys = {n["id"] for n in plan["nodes"]}
                config["bindings"] = {k: v for k, v in config["bindings"].items() if k in keys}
            config["limits"] = limits_for(plan, body.get("limits", config.get("limits", {})))
            db.execute("INSERT INTO workflow_presets(id, revision, project, name, config) VALUES (?, ?, ?, ?, ?)",
                       (key, revision, project, name.strip(), json.dumps(config)))
            return self.saved_view(db.execute("SELECT * FROM workflow_presets WHERE id=? AND revision=?",
                                              (key, revision)).fetchone())

    def edits(self, tid, body):
        action = body.get("action")
        if action not in ("preview", "apply", "reject"):
            raise TaskError("Choose a review action.")
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            if not row or row["status"] != "completed":
                raise TaskError("This task cannot edit files.", 409)
            root = row["project"]
            workflow_edits.trusted(root)
            result = json.loads(row["result"])
            if result.get("truncated") or result.get("incomplete"):
                raise TaskError("Cannot apply incomplete output.", 409)
            delivery = result.get("delivery")
            if delivery:
                if db.execute("SELECT 1 FROM delivery_rework WHERE previous=?", (tid,)).fetchone():
                    raise TaskError("This delivery was superseded by a revision.", 409)
                artifact = result["artifact"]
                if base_commit(Path(root)) != artifact["base"]:
                    raise TaskError("The project commit changed. Run the workflow again.", 409)
                edits = delivery["files"]
                if not edits:
                    raise TaskError("Review at most 16 files per delivery.", 409)
            elif json.loads(row["input"]).get("propose_edits"):
                edits = workflow_edits.parse(result["output"])
            else:
                raise TaskError("This task cannot edit files.", 409)

            def review(edit, version=None):
                if delivery:
                    return workflow_edits.delivery_review(root, artifact["workspace"], edit, version)
                return workflow_edits.review(root, edit, version)

            decided = dict(db.execute("SELECT path, decision FROM edit_decisions WHERE task=?", (tid,)))
            if action == "preview":
                files = []
                for edit in edits:
                    path = edit["path"]
                    if path in decided:
                        files.append({"path": path, "decision": decided[path]})
                        continue
                    try:
                        item = review(edit)
                    except TaskError as error:
                        files.append({"path": path, "error": str(error)})
                        continue
                    token = uuid.uuid4().hex
                    if len(self.edit_previews) >= 512:
                        self.edit_previews.pop(next(iter(self.edit_previews)))
                    self.edit_previews[token] = (tid, path, item.pop("version"), time.monotonic())
                    files.append({**item, "token": token})
                return {"files": files}
            token = body.get("token")
            preview = self.edit_previews.pop(token, None) if isinstance(token, str) else None
            if not preview or preview[0] != tid or time.monotonic() - preview[3] > 600 or preview[1] in decided:
                raise TaskError("Preview the change again.", 409)
            _, path, version, _ = preview
            if action == "apply":
                edit = next(item for item in edits if item["path"] == path)
                review(edit, version)
            db.execute("INSERT INTO edit_decisions VALUES (?, ?, ?, ?)", (tid, path, action, time.time()))
            return {"decision": action}

    def cards(self, cwd, source):
        with self.connect() as db:
            rows = db.execute("""SELECT id, expanded FROM tasks JOIN task_cards ON task = id
                                 WHERE project = ? AND source IS ? ORDER BY created DESC LIMIT 20""",
                              (str(cwd) if cwd else "", source)).fetchall()
            return [{"id": row["id"], "expanded": bool(row["expanded"])} for row in reversed(rows)]

    def set_card(self, tid, expanded):
        with self.connect() as db:
            if expanded is None:
                db.execute("DELETE FROM task_cards WHERE task = ?", (tid,))
            elif type(expanded) is bool:
                db.execute("""INSERT OR REPLACE INTO task_cards SELECT id, ? FROM tasks WHERE id = ?""",
                           (expanded, tid))
            else:
                raise TaskError("Invalid card state.")

    @staticmethod
    def native_parent(db, data, project):
        parent = data.get("native_parent")
        if not parent:
            return str(uuid.uuid4()), None
        row = db.execute("""SELECT tasks.*, root FROM tasks JOIN native_turns ON task = id
                            WHERE id = ? AND status = 'completed' AND project = ? AND source IS ?
                            AND NOT EXISTS (SELECT 1 FROM native_turns WHERE parent = ?)""",
                         (parent, project, data["source"], parent)).fetchone()
        if row:
            previous = json.loads(row["input"])
            session_id = json.loads(row["result"]).get("executor_session")
            if session_id and all(previous[key] == data[key] for key in ("executor", "model")):
                return row["root"], session_id
        raise TaskError("Resume the latest completed turn in the same project, conversation and agent.", 409)

    def review(self, tid: str) -> None:
        with self.connect() as db:
            db.execute("""DELETE FROM task_notifications WHERE task = ?
                          AND NOT EXISTS (SELECT 1 FROM tasks WHERE id = ? AND status = 'pending')""", (tid, tid))

    def start(self, cwd: Path | None, body: dict, *, source: str | None = None) -> dict:
        tid, goal, executor = body.get("id"), body.get("goal"), body.get("executor")
        if not isinstance(tid, str) or not re.fullmatch(r"[a-fA-F0-9-]{36}", tid):
            raise TaskError("Invalid task ID.")
        if not isinstance(goal, str) or not 0 < len(goal.strip()) <= INPUT_LIMIT:
            raise TaskError(f"Enter a goal of 1–{INPUT_LIMIT} characters.")
        materials = body.get("materials", "")
        if not isinstance(materials, str):
            raise TaskError("Task materials must be text.")
        materials = materials.strip()
        if materials and len(goal.strip() + MATERIAL_SEPARATOR + materials) > INPUT_LIMIT:
            raise TaskError(f"The goal and materials must fit within {INPUT_LIMIT} characters.")
        plan = None
        if body.get("template") is not None and executor in ("model", "freehand", *EXTERNAL):
            if not cwd:
                raise TaskError("Choose a project for the workflow.")
            if body["template"] == "code-review" and not materials:
                raise TaskError("Provide a patch or review materials.")
            plan = workflow_templates.bind(body)
            plan.pop("inputs")
            if plan["id"] == "batch" and not 2 <= sum(bool(x.strip()) for x in materials.splitlines()) <= 100:
                raise TaskError("Enter 2–100 nonempty lines in Materials.")
        elif body.get("template") is not None:
            raise TaskError("Choose a supported workflow executor.", 409)
        depth = plan["max_depth"] if plan else 1
        if executor not in ("demo", "model", "freehand", *EXTERNAL):
            raise TaskError("Choose a supported executor.", 409)
        if type(body.get("depth", depth)) is not int or body.get("depth", depth) != depth:
            raise TaskError(f"This task requires a depth of {depth}.", 409)
        connection = body.get("connection") if executor in ("model", "freehand") else None
        model = body.get("model") if executor != "demo" else None
        if executor in ("model", "freehand") and (not isinstance(connection, str) or not model):
            raise TaskError("Choose a connection and model.")
        if model not in (None, ""):
            models = connections.clean_models([model])
            if not models or (executor in EXTERNAL and models[0].startswith("-")):
                raise TaskError("Choose a valid model name.")
            model = models[0]
        model = model or None
        data = {"goal": goal.strip(), "executor": executor, "connection": connection, "model": model, "source": source}
        if materials:
            data["materials"] = materials
        if plan:
            roles = [node["id"] for node in plan["nodes"] if node["parent"] is not None]
            overrides = body.get("bindings", {})
            if (not isinstance(overrides, dict) or set(overrides) - set(roles)
                    or type(body.get("coordinate", False)) is not bool):
                raise TaskError("Invalid workflow role or coordination mode.")
            if (plan["id"] != "code-review" or overrides or executor != "model"
                    or body.get("coordinate") or "tree" in plan):
                lead = node_binding({"executor": executor, "model": model, "connection": body.get("connection")})
                data["inherited"] = [key for key in roles if key not in overrides]
                data["bindings"] = {**dict.fromkeys(["lead", *roles], lead),
                                    **{key: node_binding(value) for key, value in overrides.items()}}
            if "limits" in body:
                data["limits"] = limits_for(plan, body["limits"])
            delegates = body.get("delegates", [])
            if not isinstance(delegates, list) or any(
                    plan["id"] != "task-division" or key not in ("first", "second") for key in delegates):
                raise TaskError("This role cannot delegate.", 409)
            if delegates:
                data["delegates"] = sorted(set(delegates))
            if "routing" in body:
                if plan["id"] != "task-division":
                    raise TaskError("Routing requires the task division template.")
                validate_routes(data, body["routing"], {role: role for role in ROLES})
                data["routing"] = body["routing"]
            data["workflow"] = plan
            data["approval"] = body.get("approval", "ask")
            if data["approval"] not in ("ask", "auto", "full"):
                raise TaskError("Choose an approval level.")
        elif {"approval", "bindings", "coordinate", "limits", "delegates", "routing"} & body.keys():
            raise TaskError("Approval levels require a supported workflow.", 409)
        if "rework_of" in body:
            if not plan or plan["id"] not in ("feature-delivery", "bug-fix") or not isinstance(body["rework_of"], str):
                raise TaskError("Choose a delivery to revise.", 409)
            data["rework_of"] = body["rework_of"]
        if body.get("propose_edits"):
            if executor not in EXTERNAL or plan or body["propose_edits"] is not True:
                raise TaskError("Choose an external agent for project edits.", 409)
            workflow_edits.trusted(cwd)
            data["propose_edits"] = True
        if body.get("native") or "native_parent" in body:
            if body.get("native") is not True or executor not in EXTERNAL or plan:
                raise TaskError("Native sessions require an external agent.", 409)
            data["native"] = True
            if "native_parent" in body:
                parent = body["native_parent"]
                if not isinstance(parent, str) or not parent or materials:
                    raise TaskError("Choose a native turn without extra history.", 409)
                data["native_parent"] = parent
        saved, project = json.dumps(data, sort_keys=True), str(cwd) if cwd else ""
        with self.lock:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
                if row:
                    if row["input"] != saved or row["project"] != project:
                        raise TaskError("This task ID is already in use.", 409)
                    return self.public(row, True)
                if "rework_of" in data:
                    parent = db.execute("""SELECT input, result FROM tasks WHERE id=? AND project=? AND source IS ?
                                           AND status='completed'""", (data["rework_of"], project, source)).fetchone()
                    if (not parent or not json.loads(parent["result"]).get("delivery")
                            or json.loads(parent["input"])["workflow"]["id"] != plan["id"]
                            or db.execute("SELECT 1 FROM delivery_rework WHERE previous=?",
                                          (data["rework_of"],)).fetchone()):
                        raise TaskError("Choose the latest delivery in this conversation.", 409)
                    db.execute("INSERT INTO delivery_rework VALUES (?, ?)", (data["rework_of"], tid))
                state = "running"
                if plan:
                    cfg = self.workflow_config(data, cwd)
                    scope = workflow_scope(tid, project, data, cfg)
                    decision = initial_decision(data)
                    if decision[0] == "pending":
                        state = "pending"
                    else:
                        runner = self.plan_runner(tid, data, cfg, Path(project))
                elif data.get("native"):
                    root, previous = self.native_parent(db, data, project)
                    runner = self.executor(root, executor, connection, model, cwd)
                    runner.native_session(self.path.parent / "native-sessions" / root, previous)
                    db.execute("INSERT INTO native_turns VALUES (?, ?, ?)", (tid, root, data.get("native_parent")))
                else:
                    runner = self.executor(tid, executor, connection, model, cwd)
                db.execute("""INSERT INTO tasks (id, project, created, status, owner, title, source, input, result)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}')""",
                           (tid, project, time.time(), state, self.owner, data["goal"].splitlines()[0][:80],
                            source, saved))
                db.execute("INSERT INTO workflow_runs VALUES (?, ?, NULL, ?)", (tid, tid, os.getpid()))
                if body.get("inline") is True:
                    db.execute("INSERT INTO task_cards VALUES (?, 1)", (tid,))
                if plan:
                    self.event(db, tid, "approval", audit(scope, *decision, data, cfg.get("base")))
                self.event(db, tid, "status", {"status": state})
                if state == "pending":
                    db.execute("INSERT INTO task_notifications VALUES (?, ?)", (tid, time.time()))
            if state == "running":
                self.launch(tid, data, runner)
            return self.detail(tid)

    def reconcile(self, tid, body):
        if body != {"checked": True} or body["checked"] is not True:
            raise TaskError("Verify outstanding work before reconciling.", 409)
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            run = db.execute("SELECT * FROM workflow_runs WHERE task=?", (tid,)).fetchone()
            if (not row or row["status"] not in ACTIVE or row["owner"] == self.owner
                    or not workflow_recovery.inspect_run(db, tid, run)["can_reconcile"]):
                raise TaskError("Cannot confirm that the previous owner exited.", 409)
            data = json.loads(row["input"])
            latest = db.execute("""SELECT data FROM task_events WHERE task=? AND kind='node'
                                   ORDER BY seq DESC LIMIT 1""", (tid,)).fetchone()
            last = json.loads(latest["data"]) if latest else {}
            state, result = "failed", {"error": "Previous service exited before recording the final result."}
            if row["status"] == "stopping":
                state, result = "stopped", {}
            elif last.get("node") == "lead" and last["status"] == "completed":
                state, result = "completed", last["result"]
                if data.get("workflow", {}).get("id") == "batch":
                    items = workflow_recovery.checkpoint(db, tid, data)["partial"]
                    result["output"] += "\n\n" + "\n".join(f"{k}. {items[k]}" for k in sorted(items, key=int))
                result["cost_usd"] = result["usage"] = None
            db.execute("UPDATE tasks SET status=?,result=? WHERE id=?", (state, json.dumps(result), tid))
            self.event(db, tid, "status", {"status": state, "reconciled": True})
            db.execute("INSERT OR REPLACE INTO task_notifications VALUES (?, ?)", (tid, time.time()))
        return self.detail(tid)

    def retry(self, tid, body):
        if body:
            raise TaskError("Retry uses the saved workflow.")
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            if not row or row["status"] != "failed":
                raise TaskError("Choose a failed workflow.", 409)
            data = json.loads(row["input"])
            if "workflow" not in data:
                raise TaskError("Choose a failed workflow.", 409)
            run = db.execute("SELECT root FROM workflow_runs WHERE task=?", (tid,)).fetchone()
            root = run["root"] if run else tid
            existing = db.execute("""SELECT t.id FROM workflow_runs r JOIN tasks t ON r.task=t.id
                                     WHERE r.previous=? AND t.status NOT IN ('rejected','stopped')
                                     ORDER BY t.created DESC LIMIT 1""", (tid,)).fetchone()
            if existing:
                return self.detail(existing["id"])
            project = Path(row["project"])
            if not project.is_dir() or str(project.resolve()) != row["project"]:
                raise TaskError("The workflow project has changed.", 409)
            cfg = self.workflow_config(data, project)
            approval = db.execute("""SELECT data FROM task_events WHERE task=? AND kind='approval'
                                     ORDER BY seq DESC LIMIT 1""", (tid,)).fetchone()
            if not approval or workflow_scope(tid, row["project"], data, cfg) != json.loads(approval["data"])["scope"]:
                raise TaskError("Workflow scope changed. Edit and resubmit the plan.", 409)
            data["resume"] = workflow_recovery.checkpoint(db, tid, data)
            data["approval"] = "ask"
            new = str(uuid.uuid4())
            scope = workflow_scope(new, row["project"], data, cfg)
            if not run:
                db.execute("INSERT INTO workflow_runs VALUES (?, ?, NULL, NULL)", (tid, tid))
            db.execute("INSERT INTO workflow_runs VALUES (?, ?, ?, ?)", (new, root, tid, os.getpid()))
            db.execute("""INSERT INTO tasks (id,project,created,status,owner,title,source,input,result)
                          VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, '{}')""",
                       (new, row["project"], time.time(), self.owner, row["title"], row["source"], json.dumps(data)))
            self.event(db, new, "approval", audit(scope, "pending", "user", "ask", data, cfg.get("base")))
            self.event(db, new, "status", {"status": "pending"})
            db.execute("INSERT INTO task_notifications VALUES (?, ?)", (new, time.time()))
        return self.detail(new)

    def revise(self, tid, body):
        with self.lock:
            entry = self.running.get(tid)
            if not entry or entry[0].is_set() or not isinstance(entry[1], PlanRun):
                raise TaskError("No pending plan.", 409)
            runner = entry[1]
        if "instruction" in body:
            return runner.routing.propose(body, runner.propose)
        runner.routing.approve(body)
        return {"ok": True}

    def permissions(self, tid, body):
        with self.lock:
            entry = self.running.get(tid)
            if not entry or entry[0].is_set() or not isinstance(entry[1], PlanRun):
                raise TaskError("Workflow not running.", 409)
            entry[1].routing.permissions.change(body)
        return {"ok": True}

    def decide(self, tid, body):
        choice = body.get("decision")
        if choice not in ("approve", "reject", "edit") or set(body) != {"scope", "decision"}:
            raise TaskError("Invalid approval decision.")
        with self.lock:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
                last = db.execute("""SELECT data FROM task_events WHERE task = ? AND kind = 'approval'
                                     ORDER BY seq DESC LIMIT 1""", (tid,)).fetchone()
                if not row or not last or json.loads(last["data"])["scope"] != body["scope"]:
                    raise TaskError("This approval is no longer valid.", 409)
                if row["status"] != "pending":
                    if json.loads(last["data"])["reason"] == choice:
                        return self.public(row, True)
                    raise TaskError("This approval has already closed.", 409)
                data = json.loads(row["input"])
                state = "rejected"
                if choice == "approve":
                    project = Path(row["project"])
                    cfg = self.workflow_config(data, project)
                    plan = data["workflow"]
                    reference = {"template": plan["id"], "version": plan["version"]}
                    if "tree" in plan:
                        reference["tree"] = plan["tree"]
                    current = workflow_templates.bind(reference)
                    current.pop("inputs")
                    if (current != plan or not project.is_dir() or str(project.resolve()) != row["project"]
                            or workflow_scope(tid, row["project"], data, cfg) != body["scope"]):
                        raise TaskError("Workflow scope changed. Edit and resubmit the plan.", 409)
                    runner = self.plan_runner(tid, data, cfg, Path(project))
                    state = "running"
                self.close_approval(db, tid, body["scope"], state, choice)
            if state == "running":
                self.launch(tid, data, runner)
            return self.detail(tid)

    def close_approval(self, db, tid, scope, state, choice):
        saved = db.execute("SELECT input FROM tasks WHERE id = ?", (tid,)).fetchone()
        request = json.loads(db.execute("SELECT data FROM task_events WHERE task = ? AND kind = 'approval'",
                                        (tid,)).fetchone()["data"])
        db.execute("UPDATE tasks SET status = ?, owner = ? WHERE id = ?", (state, self.owner, tid))
        db.execute("DELETE FROM task_notifications WHERE task = ?", (tid,))
        if state == "running":
            db.execute("INSERT OR IGNORE INTO workflow_runs VALUES (?, ?, NULL, ?)", (tid, tid, os.getpid()))
            db.execute("UPDATE workflow_runs SET pid=? WHERE task=?", (os.getpid(), tid))
        outcome = "approved" if state == "running" else state
        result = audit(scope, outcome, "user", choice, json.loads(saved["input"]), request.get("base"))
        self.event(db, tid, "approval", result)
        self.event(db, tid, "status", {"status": state})

    def launch(self, tid, data, runner):
        self.running[tid] = (threading.Event(), runner)
        worker = threading.Thread(target=self.execute, args=(tid, data), daemon=True)
        try:
            worker.start()
        except RuntimeError:
            self.finish(tid, "failed", {"error": "The task worker could not start."})

    def workflow_config(self, data, cwd):
        if "bindings" not in data:
            return self.model_config(data["connection"], data["model"], cwd)
        resolved = {}
        if data["workflow"]["id"] in ("feature-delivery", "bug-fix"):
            resolved["base"] = base_commit(cwd)
        for key, route in data["bindings"].items():
            name = route["executor"]
            if name in EXTERNAL:
                resolved[key] = command_identity(CommandTask(name, cwd, route["model"]), "base" in resolved)
            else:
                if name == "freehand" and not freehand_available():
                    raise TaskError("Freehand tool tasks require an available macOS shell sandbox.", 409)
                resolved[key] = self.model_config(route["connection"], route["model"], cwd)
        return resolved

    def plan_runner(self, tid, data, cfg, cwd):
        delivery = None
        if data["workflow"]["id"] in ("feature-delivery", "bug-fix"):
            delivery = Delivery(cwd, self.path.parent / "task-runs" / tid / "delivery", cfg["base"])

        def log(change):
            with self.connect() as db:
                self.event(db, tid, "plan_change", change)

        routing = Routing(data, log)

        def track(pid, route):
            with self.connect() as db:
                self.event(db, tid, "process", {"pid": pid, "route": route})

        def create(key, attempt):
            route = data.get("bindings", {}).get(key, data)
            name = route["executor"]
            config = cfg[key] if "bindings" in data else cfg
            if not cwd.is_dir() or cwd.resolve() != cwd:
                raise TaskError("The workflow project has changed.", 409)
            workdir = delivery.workspace(key) if delivery else cwd
            if name in EXTERNAL:
                runner = CommandTask(name, workdir, route["model"])
                runner.on_process = lambda pid: track(pid, key)
                if command_identity(runner, delivery is not None) != config:
                    raise TaskError("Workflow agent changed after approval.", 409)
                return runner
            if name == "freehand":
                runner = FreehandTask(workdir, config)
                runner.on_process = lambda pid: track(pid, key)
                return runner
            return self.direct_model(f"{tid}-{key}-{attempt}", config)

        return PlanRun(data["workflow"], create, routing, coordinated="bindings" in data, delivery=delivery,
                       limits=data.get("limits"), delegates=data.get("delegates", ()))

    def executor(self, tid: str, executor: str, connection: str | None, model: str | None, cwd: Path | None):
        if executor == "demo":
            return None
        if executor in EXTERNAL:
            workdir = cwd or self.path.parent / "task-runs" / tid
            if cwd is None:
                workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
            return CommandTask(executor, workdir, model)
        cfg = self.model_config(connection, model, cwd, executor)
        if executor == "freehand":
            return FreehandTask(cwd, cfg)
        return self.direct_model(tid, cfg)

    @staticmethod
    def model_config(connection, model, cwd, executor="model"):
        try:
            cfg, _ = connections.session_route(connection, model, cwd or Path.home())
        except WorkbenchError as exc:
            raise TaskError(str(exc), exc.status) from None
        if cfg.get("provider") not in MODEL_PROVIDERS:
            raise TaskError("This connection does not support the selected task executor.", 409)
        if executor == "model" and (cfg.get("request_extra") or cfg.get("reasoning_effort") == "persistent"):
            raise TaskError("Use a connection without request overrides or persistent reasoning for model-only tasks.")
        return cfg

    def direct_model(self, tid, cfg):
        agent = DirectModel(self.path.parent / "task-runs" / tid)
        agent.cfg.update(cfg, stream=True, cache_keepalive_s=0, stream_idle_timeout_ms=30_000)
        agent.provider = providers.get(cfg["provider"])
        return agent

    def execute(self, tid: str, data: dict) -> None:
        stopped, runner = self.running[tid]
        output, pending, flushed = 0, [], 0.0

        def emit(text: str, force: bool = False) -> None:
            nonlocal output, flushed
            if not isinstance(text, str):
                return
            part = text[:max(0, OUTPUT_LIMIT - output)]
            if part:
                pending.append(part)
                output += len(part)
            if pending and (force or time.monotonic() - flushed >= .1):
                with self.connect() as db:
                    self.event(db, tid, "text", {"text": "".join(pending)})
                pending.clear()
                flushed = time.monotonic()

        tool_events = 0
        tool_lock = threading.Lock()

        def tool(name: str, started: bool, node=None) -> None:
            nonlocal tool_events
            if not isinstance(name, str) or not re.fullmatch(r"[\w.:-]{1,64}", name):
                return
            with tool_lock:
                if tool_events >= 200:
                    return
                tool_events += 1
            with self.connect() as db:
                self.event(db, tid, "tool", {"name": name, "started": started, "node": node})

        def progress(node_id: str, state: str, result: dict) -> None:
            with self.connect() as db:
                if state == "pending" and "delegate" in result:
                    self.event(db, tid, "delegation", {"id": node_id, **result,
                                                       "binding": data["bindings"][result["route"]]})
                self.event(db, tid, "node", {"node": node_id, "status": state, "result": result})

        def on_call(key, parent, phase):
            with self.connect() as db:
                self.event(db, tid, "call", {"node": key, "parent": parent, "phase": phase})

        status, result = "completed", {}
        seconds = data.get("limits", {}).get("seconds", TOOL_TIMEOUT)
        timer = threading.Timer(seconds, runner.cancel) if runner else None
        try:
            if stopped.is_set():
                raise Cancelled()
            if runner:
                if isinstance(runner, (CommandTask, FreehandTask)):
                    def track(pid):
                        with self.connect() as db:
                            self.event(db, tid, "process", {"pid": pid, "route": "lead"})
                    runner.on_process = track
                timer.start()
                prompt = data["goal"]
                if data.get("materials"):
                    prompt += MATERIAL_SEPARATOR + data["materials"]
                if isinstance(runner, PlanRun):
                    result = runner.run_task(prompt, emit, progress, tool, on_call)
                else:
                    result = runner.run_task(prompt, emit, tool)
                if result.get("error"):
                    status = "failed"
                if len(result.get("output", "")) > OUTPUT_LIMIT:
                    result.update(output=result["output"][:OUTPUT_LIMIT], truncated=True)
            else:
                sample = ("Sample review\n", "No files were read or modified.\n",
                          "This example verifies task output, progress and cancellation.")
                for line in sample:
                    if stopped.wait(.55):
                        raise Cancelled()
                    emit(line)
                result = {"output": "".join(sample)}
        except Cancelled:
            status, result = "failed", {"error": "The task timed out."}
        except (TaskError, auth.NeedLogin) as exc:
            status = "failed"
            result = {"error": str(exc) if isinstance(exc, TaskError) else "Connect this model in Settings."}
        except providers.HTTPStatusError as exc:
            status, result = "failed", {"error": f"The model service returned HTTP {exc.status}."}
        except Exception:  # SDK and CLI exceptions may include endpoint URLs, payloads and credentials.
            label = LABELS.get(data["executor"], "The model")
            status, result = "failed", {"error": f"{label} could not finish. Check its connection and try again."}
        finally:
            if timer:
                timer.cancel()
            try:
                emit("", force=True)
            finally:
                self.finish(tid, status, result)

    def finish(self, tid: str, status: str, result: dict) -> None:
        with self.lock:
            stopped, _ = self.running[tid]
            if stopped.is_set():
                status, result = "stopped", {}
            with self.connect() as db:
                db.execute("UPDATE tasks SET status = ?, result = ? WHERE id = ?", (status, json.dumps(result), tid))
                self.event(db, tid, "status", {"status": status})
                if status in ("completed", "failed"):
                    db.execute("INSERT INTO task_notifications VALUES (?, ?)", (tid, time.time()))
            self.running.pop(tid)

    def stop(self, tid: str) -> dict:
        with self.lock:
            entry = self.running.get(tid)
            if not entry:
                with self.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    pending = db.execute("""SELECT data FROM task_events JOIN tasks ON tasks.id = task_events.task
                                            WHERE task = ? AND kind = 'approval' AND status = 'pending'""",
                                         (tid,)).fetchone()
                    if pending:
                        self.close_approval(db, tid, json.loads(pending["data"])["scope"], "stopped", "stop")
            elif not entry[0].is_set():
                with self.connect() as db:
                    db.execute("UPDATE tasks SET status = 'stopping' WHERE id = ?", (tid,))
                    self.event(db, tid, "status", {"status": "stopping"})
                stopped, agent = entry
                stopped.set()
                if agent:
                    agent.cancel()
            return self.detail(tid)

    def close(self) -> None:
        with self.lock:
            for stopped, agent in self.running.values():
                stopped.set()
                if agent:
                    agent.cancel()
