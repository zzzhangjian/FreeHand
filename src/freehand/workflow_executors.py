"""Adapters for Freehand and local agent CLIs used by single-layer workflow tasks."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading

from freehand import session
from freehand.runtime import auth, osutil
from freehand.runtime.agent import Agent, Cancelled

OUTPUT_LIMIT = 64_000
LINE_LIMIT = 512_000
TOOL_TIMEOUT = 180
EXTERNAL = ("codex", "claude", "pi", "opencode")
LABELS = {"freehand": "Freehand", "codex": "Codex", "claude": "Claude Code", "pi": "Pi", "opencode": "OpenCode"}
CLI_VERSION = re.compile(rb"\b\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?\b")
OPENCODE_PERMISSIONS = {"*": "deny", "read": "allow", "glob": "allow", "grep": "allow", "list": "allow"}
OPENCODE_MIN_VERSION = (1, 19, 6)
SEATBELT = Path("/usr/bin/sandbox-exec")
BASH_PROFILE = """(version 1)
(allow default)
(deny file-write*)
(allow file-write-data (literal "/dev/null"))
(deny network*)
(deny file-read* (subpath (param "USER_DIR")))
(allow file-read* (subpath (param "PROJECT_DIR")) (subpath (param "SESSION_DIR")))
(deny file-read-data (subpath (param "KEYS_DIR")) (literal (param "FREEHAND_AUTH")))
"""
PROJECT_READ_ONLY = '(version 1)(allow default)(deny file-write* (subpath (param "PROJECT_DIR")))'


class TaskError(ValueError):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def agent_binary(name: str) -> str | None:
    if path := shutil.which(name):
        return path
    home = Path.home()
    directories = [home / ".local/bin", home / f".{name}/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    versions = sorted((home / ".nvm/versions/node").glob("v*/bin"), reverse=True)
    return shutil.which(name, path=os.pathsep.join(map(str, [*directories, *versions])))


def agent_environment(binary: str) -> dict[str, str]:
    # Finder's environment can find the script through a fallback directory while its shebang still needs Node.
    return {**os.environ, "PATH": str(Path(binary).parent) + os.pathsep + os.environ.get("PATH", os.defpath)}


def opencode_version_supported(version: bytes) -> bool:
    return bool(re.fullmatch(rb"1\.\d+\.\d+", version)
                and tuple(map(int, version.split(b"."))) >= OPENCODE_MIN_VERSION)


def opencode_environment(binary: str, *, run: bool = False) -> dict[str, str]:
    root = (auth.home() / "workflow-opencode").resolve()
    env = {key: value for key, value in agent_environment(binary).items() if not key.startswith("OPENCODE_")}
    data = Path(env.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not data.is_absolute() or not (data / "opencode").is_dir():
        data = root / "data"
    if run:
        try:
            credentials = json.loads((data / "opencode/auth.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            credentials = {}
        if isinstance(credentials, dict) and any(
            isinstance(value, dict) and value.get("type") == "wellknown" for value in credentials.values()
        ):
            raise TaskError("OpenCode loads remote configuration through this login. Use a provider API key.")
    # Isolate config and session storage while keeping OpenCode's provider login in its standard data folder.
    config = {"permission": OPENCODE_PERMISSIONS, "share": "disabled", "autoupdate": False,
              "agent": {"build": {"permission": OPENCODE_PERMISSIONS}}}
    env.update(XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_HOME=str(data), XDG_CACHE_HOME=str(root / "cache"),
               XDG_STATE_HOME=str(root / "state"), OPENCODE_TEST_HOME=str(root),
               OPENCODE_DISABLE_PROJECT_CONFIG="1", OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DB=":memory:",
               OPENCODE_CONFIG_CONTENT=json.dumps(config), OPENCODE_PERMISSION=json.dumps(OPENCODE_PERMISSIONS))
    return env


def command_available(name: str, binary: str | None) -> bool:
    return bool(name in EXTERNAL and binary
                and (not osutil.WINDOWS or Path(binary).suffix.lower() not in (".cmd", ".bat")))


def freehand_available() -> bool:
    return sys.platform == "darwin" and os.access(SEATBELT, os.X_OK)


class FreehandTask(Agent):
    def __init__(self, cwd: Path | None, config: dict) -> None:
        if not freehand_available():
            raise TaskError("Freehand tool tasks require an available macOS shell sandbox.", 409)
        if config.get("request_extra") or config.get("reasoning_effort") == "persistent":
            raise TaskError("Use a connection without request overrides or persistent reasoning for this task.")
        config = {**config, "max_turns": 12, "cache_keepalive_s": 0, "stream_idle_timeout_ms": 30_000,
                  "shell_environment_policy": {"inherit": "core", "ignore_default_excludes": False}}
        root = session.create(cwd, interactive=False, config=config)
        super().__init__(root)
        self.log_to_stderr = False
        self.on_process = None
        self.workdir = cwd or Path(session.info(root)["cwd"])
        self.trusted = cwd is not None and session.trust(cwd) is True
        self.bash_prefix = (str(SEATBELT), "-p", BASH_PROFILE, "-D", f"USER_DIR={Path.home().resolve()}",
                            "-D", f"PROJECT_DIR={self.workdir.resolve()}", "-D", f"SESSION_DIR={root.resolve()}",
                            "-D", f"KEYS_DIR={Path.home().resolve() / '.ssh'}",
                            "-D", f"FREEHAND_AUTH={auth.home().resolve() / 'auth.json'}")

    def tool_bash(self, args: dict, k: int) -> str:
        try:
            timeout = int(float(args.get("timeout_s", self.cfg.get("bash_timeout_s") or 120)))
        except (ValueError, TypeError, OverflowError):
            return "bash: timeout_s must be a number of seconds"
        return super().tool_bash({**args, "timeout_s": min(timeout, 45)}, k)

    def _wait_command(self, proc, timeout: int) -> int:
        try:
            if self.on_process:
                self.on_process(proc.pid)
            return super()._wait_command(proc, timeout)
        finally:
            osutil.kill_tree(proc)

    def run_task(self, goal, emit, tool) -> dict:
        def observe(kind, data):
            if kind == "stream" and data.get("event") == "response.output_text.delta":
                emit(data["data"].get("delta", ""))
            elif kind in ("tool_start", "tool_end"):
                tool("bash", kind == "tool_start")

        self.observer = observe
        self.start()
        self._check_cancel()
        if session.credentials_problem(self.cfg):
            raise TaskError("Connect this Freehand model in Settings before running the task.", 409)
        context = session.context_block(self.workdir, project=self.trusted)
        status, answer = self.submit(context + goal, clear_cancel=False, interactive=False)
        if status not in ("replied", "done"):
            return {"error": f"Freehand ended the task with status {status}.", "status": status}
        usage = {key: self.meta[key] for key in ("input_tokens", "output_tokens")}
        return {"output": answer, "usage": usage, "actual_model": self.cfg["model"], "executor_session": self.h.name,
                "cost_usd": self.meta["cost_usd"] if self.meta.get("cost_known") else None}


def cli_args(name: str, model: str | None) -> list[str]:
    choice = ["--model", model] if model else []
    if name == "codex":
        return ["--ask-for-approval", "never", "exec", "--json", "--ephemeral", "--skip-git-repo-check",
                "--sandbox", "read-only", "--ignore-user-config", "--web-search", "disabled",
                "--disable", "hooks", "--disable", "multi_agent", "--disable", "multi_agent_v2",
                "-c", 'approval_policy="never"', "-c", "mcp_servers={}",
                "-c", 'shell_environment_policy.inherit="core"', *choice, "-"]
    if name == "claude":
        return ["--print", "--verbose", "--output-format", "stream-json", "--include-partial-messages",
                "--restricted", "--safe-mode", "--no-session-persistence", "--strict-mcp-config",
                "--disable-slash-commands", *choice, "--tools", "Read,Glob,Grep"]
    if name == "opencode":
        return ["run", "--pure", "--format", "json", "--agent", "build", "--title", "WorkFreeHand task", *choice]
    return ["--mode", "json", "--print", "--no-session", "--no-extensions", "--no-mcp", "--no-skills",
            "--no-prompt-templates", "--no-approve", "--offline", "--tools", "read,grep,find,ls", *choice]


def message_text(message: dict) -> str:
    return "".join(block["text"] for block in message.get("content", []) if isinstance(block, dict)
                   and block.get("type") == "text" and isinstance(block.get("text"), str))


def token_usage(usage, input_key="input_tokens", output_key="output_tokens") -> dict | None:
    if not isinstance(usage, dict):
        return None
    counts = {"input_tokens": usage.get(input_key), "output_tokens": usage.get(output_key)}
    return counts if all(type(n) is int and n >= 0 for n in counts.values()) else None


class Events:
    def __init__(self, emit, tool) -> None:
        self.emit, self.tool = emit, tool
        self.answer = ""
        self.model = self.session = None
        self.usage = self.cost = None
        self.done = self.failed = False
        self.error = None

    def codex(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "thread.started":
            self.session = event.get("thread_id")
        elif kind in ("item.started", "item.completed"):
            item = event.get("item") or {}
            if item.get("type") == "agent_message" and kind == "item.completed":
                self.answer = item.get("text") or ""
                self.emit(self.answer + "\n\n")
            elif item.get("type") in ("command_execution", "mcp_tool_call"):
                self.tool(item["type"], kind == "item.started")
        elif kind == "turn.completed":
            self.done = True
            self.usage = token_usage(event.get("usage"))
        elif kind == "turn.failed":
            self.failed = True

    def claude(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "stream_event":
            block = event.get("event") or {}
            delta = block.get("delta") or {}
            if delta.get("type") == "text_delta":
                self.emit(delta.get("text", ""))
            content = block.get("content_block") or {}
            if block.get("type") == "content_block_start" and content.get("type") == "tool_use":
                self.tool(content.get("name", ""), True)
        elif kind == "assistant":
            message = event.get("message") or {}
            self.model = message.get("model") or self.model
        elif kind == "result":
            self.failed = bool(event.get("is_error")) or event.get("subtype") != "success"
            self.done = not self.failed
            self.answer, self.session = event.get("result") or "", event.get("session_id")
            self.usage, self.cost = token_usage(event.get("usage")), event.get("total_cost_usd")

    def pi(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "message_update":
            update = event.get("assistantMessageEvent") or {}
            if update.get("type") == "text_delta":
                self.emit(update.get("delta", ""))
        elif kind in ("tool_execution_start", "tool_execution_end"):
            self.tool(event.get("toolName", ""), kind == "tool_execution_start")
        elif kind == "agent_end":
            messages = event.get("messages") or []
            final = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("role") == "assistant"), {})
            self.failed = final.get("stopReason") in ("error", "aborted", "toolUse")
            self.done, self.model = bool(final) and not self.failed, final.get("model")
            self.answer = message_text(final)
            usages = [m["usage"] for m in messages if isinstance(m, dict) and m.get("role") == "assistant"
                      and isinstance(m.get("usage"), dict)]
            counts = [token_usage(usage, "input", "output") for usage in usages]
            if counts and all(counts):
                self.usage = {key: sum(count[key] for count in counts) for key in counts[0]}
            costs = [(usage.get("cost") or {}).get("total") for usage in usages]
            if costs and all(type(cost) in (float, int) and math.isfinite(cost) and cost >= 0 for cost in costs):
                self.cost = sum(costs)

    def opencode(self, event: dict) -> None:
        kind, part = event.get("type"), event.get("part") or {}
        if kind == "step_start":
            self.session = event.get("sessionID")
            self.answer = ""
            self.done = False
        elif kind == "text" and isinstance(part.get("text"), str):
            text = part["text"]
            self.answer = (self.answer + text)[:OUTPUT_LIMIT + 1]
            self.emit(text)
        elif kind == "tool_use":
            self.tool(part.get("tool", ""), False)
        elif kind == "step_finish":
            self.done = part.get("reason") == "stop"
            counts = token_usage(part.get("tokens"), "input", "output")
            if counts:
                previous = self.usage or {}
                self.usage = {key: previous.get(key, 0) + count for key, count in counts.items()}
            cost = part.get("cost")
            if type(cost) in (int, float) and math.isfinite(cost) and cost >= 0:
                self.cost = (self.cost or 0) + cost
        elif kind == "error":
            self.failed = True
            error = event.get("error") or {}
            data = error.get("data") or {}
            status = data.get("statusCode")
            message = data.get("message")
            if error.get("name") == "ProviderModelNotFoundError" or (
                status == 400 and isinstance(message, str) and "model is not supported" in message.lower()
            ):
                self.error = "OpenCode could not use this model. Choose a model supported by the connected provider."
            elif error.get("name") == "ProviderAuthError" or status == 401:
                self.error = "OpenCode could not authenticate. Sign in again or check the provider API key."
            elif status == 403:
                self.error = "The OpenCode provider denied access. Check the account's model permissions."
            elif status == 429:
                self.error = "The OpenCode provider rate-limited this request. Check its limits before retrying."


class CommandTask:
    def __init__(self, name: str, cwd: Path, model: str | None) -> None:
        self.name, self.cwd = name, cwd
        self.binary = agent_binary(name)
        if not self.binary:
            raise TaskError(f"Install {LABELS[name]} or make it available to the desktop service.", 409)
        if not command_available(name, self.binary):
            raise TaskError(f"Configure a native {LABELS[name]} executable for workflow tasks on Windows.", 409)
        self.native_dir = None
        self.argv = [self.binary, *cli_args(name, model)]
        if name != "codex" and freehand_available():
            self.argv = [str(SEATBELT), "-p", PROJECT_READ_ONLY, "-D", f"PROJECT_DIR={cwd.resolve()}", *self.argv]
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.process = None
        self.on_process = None

    def native_session(self, directory: Path, previous: str | None) -> None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.native_dir = directory
        if previous is not None:
            pattern = (r"ses_[a-zA-Z0-9_-]{1,128}" if self.name == "opencode"
                       else r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
            if not isinstance(previous, str) or not re.fullmatch(pattern, previous):
                raise TaskError("This agent did not return a usable session ID.", 409)
        if self.name == "codex":
            self.argv.remove("--ephemeral")
            if previous:
                self.argv[-1:] = ["resume", previous, "-"]
        elif self.name == "claude":
            self.argv.remove("--no-session-persistence")
            if previous:
                self.argv.extend(["--resume", previous])
        elif self.name == "pi":
            self.argv.remove("--no-session")
            self.argv.extend(["--session-dir", str(directory), "--session" if previous else "--session-id",
                              previous or directory.name])
        elif self.name == "opencode" and previous:
            self.argv.extend(["--session", previous])

    def cancel(self) -> None:
        with self.lock:
            self.cancelled.set()
            if self.process:
                osutil.kill_tree(self.process)

    def run_task(self, goal, emit, tool) -> dict:
        events = Events(emit, tool)
        read_event = getattr(events, self.name)
        env = agent_environment(self.binary)
        if self.name == "opencode":
            env = opencode_environment(self.binary, run=True)
            if self.native_dir:
                env["OPENCODE_DB"] = str(self.native_dir / "session.sqlite")
            # OpenCode uses the inherited PWD to locate the project even when the process has a new working directory.
            env["PWD"] = str(self.cwd.resolve())
            try:
                result = subprocess.run([self.binary, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                                        cwd=Path.home(), env=env, timeout=4)
            except (OSError, subprocess.TimeoutExpired):
                raise TaskError("Could not check the OpenCode version. Check its installation.") from None
            version = CLI_VERSION.search(result.stdout[:4096])
            if result.returncode or not version or not opencode_version_supported(version[0]):
                raise TaskError("WorkFreeHand requires a working OpenCode 1.x release, version 1.19.6 or later.")
        # Keep prompts out of process arguments, and do not persist arbitrary CLI stderr or raw event payloads.
        with tempfile.TemporaryFile() as prompt:
            prompt.write(goal.encode("utf-8"))
            prompt.seek(0)
            with self.lock:
                if self.cancelled.is_set():
                    raise Cancelled()
                try:
                    proc = osutil.popen(self.argv, cwd=self.cwd,
                                        stdin=prompt, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env=env)
                except OSError:
                    raise TaskError(f"Could not start {LABELS[self.name]}. Check its installation.") from None
                self.process = proc
            try:
                with proc.stdout as stdout:
                    if self.on_process:
                        self.on_process(proc.pid)
                    while not self.cancelled.is_set():
                        line = stdout.readline(LINE_LIMIT + 1)
                        if not line:
                            break
                        if len(line) > LINE_LIMIT:
                            raise TaskError("The external agent returned an event larger than the supported limit.")
                        try:
                            event = json.loads(line)
                            if isinstance(event, dict):
                                read_event(event)
                        except (ValueError, TypeError, AttributeError):
                            continue
                code = proc.wait()
            finally:
                with self.lock:
                    osutil.kill_tree(proc)
                    proc.wait()
                    self.process = None
        if self.cancelled.is_set():
            raise Cancelled()
        if events.error:
            raise TaskError(events.error)
        if code != 0 or events.failed or not events.done:
            suffix = f" (exit {code})" if code != 0 else ""
            raise TaskError(f"{LABELS[self.name]} did not complete the task{suffix}. Check its login and version.")
        if not isinstance(events.answer, str) or not events.answer.strip():
            raise TaskError(f"{LABELS[self.name]} completed without a text answer.")
        if self.native_dir and self.name == "pi":
            events.session = self.native_dir.name
        cost = events.cost
        return {"output": events.answer, "usage": events.usage,
                "actual_model": events.model if isinstance(events.model, str) else None,
                "executor_session": events.session if isinstance(events.session, str) else None,
                "cost_usd": cost if type(cost) in (int, float) and math.isfinite(cost) and cost >= 0 else None}
