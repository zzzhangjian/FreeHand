"""Reconstruct a workflow checkpoint from committed scheduler events, never from model claims."""
from __future__ import annotations

import json
import os

from freehand.workflow_review import TARGETS


def owner_gone(pid):
    if not pid or pid <= 0:
        return False
    try:
        if os.name == "nt":
            import ctypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x100000, False, pid)
            if not handle:
                return ctypes.get_last_error() == 87
            try:
                return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0
            finally:
                kernel.CloseHandle(ctypes.c_void_p(handle))
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        pass
    return False


def events(db, tid):
    rows = db.execute("""SELECT kind,data FROM task_events WHERE task=? AND kind IN
                         ('node','plan_change','delegation','call','process') ORDER BY seq""", (tid,))
    for row in rows:
        yield row["kind"], json.loads(row["data"])


def inspect_run(db, tid, run):
    outstanding, sessions, processes = {}, {}, {}
    for kind, event in events(db, tid):
        key = event.get("node")
        if kind == "process":
            processes[event["pid"]] = event["route"]
        elif kind == "call":
            outstanding[key] = event["phase"]
        elif kind == "node":
            result = event["result"]
            if result.get("executor_session"):
                sessions[key] = result["executor_session"]
            if event["status"] != "running" or result.get("decision"):
                outstanding.pop(key, None)
    active = [route for pid, route in processes.items() if not owner_gone(pid)]
    return {"can_reconcile": bool(run and owner_gone(run["pid"]) and not active),
            "outstanding": outstanding, "sessions": sessions, "active": active}


def checkpoint(db, tid, data):
    plan = data["workflow"]
    kind = plan["id"]
    prior = data.pop("resume", {})
    done, focus = prior.get("done", {}), prior.get("focus", {})
    routes, children = prior.get("routes", {}), prior.get("children", {})
    partial = prior.get("partial", {})
    policy = prior.get("policy")
    feedback = prior.get("feedback", "")
    for event_kind, event in events(db, tid):
        if event_kind == "delegation":
            children[event["id"]] = event
        elif event_kind == "plan_change":
            if event.get("actor") == "user":
                focus.update(event["focus"])
                routes.update(event["routes"])
            if event.get("actor") == "permissions":
                policy = {"level": "ask", "delegation": event["delegation"], "fallback": event["fallback"]}
        elif event_kind == "node":
            key, result = event["node"], event["result"]
            if result.get("phase") == "plan" and result.get("decision"):
                focus.update(result["decision"])
            decision = result.get("decision", {})
            if key == "lead" and result.get("phase") != "plan" and "revise" in decision:
                feedback = decision["feedback"]
                targets = decision["revise"]
                for target in targets if isinstance(targets, list) else [targets]:
                    old = done.pop(target, {})
                    if kind == "batch" and not old.get("missing"):
                        partial = {k: v for k, v in partial.items() if int(k) % 2 != (target == "odd")}
            if event["status"] == "completed":
                done[key] = result
                if kind == "batch" and key in ("odd", "even"):
                    partial.update({k: v for k, v in json.loads(result["output"]).items() if v})
            else:
                done.pop(key, None)

    if policy:
        if not policy["fallback"]:
            data.get("routing", {}).pop("fallback", None)
        if not policy["delegation"]:
            data.pop("delegates", None)
            data.get("routing", {}).pop("children", None)
    # A negative check is an execution success but invalidates the candidate and its consumers.
    invalid = {k for k, v in done.items() if v.get("missing") or v.get("passed") is False}
    if any(v.get("passed") is False for v in done.values()):
        invalid.update(TARGETS[kind])
        feedback = "\n".join(v["output"] for v in done.values() if v.get("passed") is False)[:2000]
    for node in plan["nodes"]:
        if node["id"] not in done:
            invalid.add(node["id"])
    while True:
        affected = {n["id"] for n in plan["nodes"] if invalid.intersection(n["dependencies"])}
        if affected <= invalid:
            break
        invalid.update(affected)
    if kind == "feature-delivery" and "implement" in invalid:
        for key in ("implement", "test"):
            focus.pop(key, None)
    for key in invalid:
        done.pop(key, None)
    return {"done": done, "focus": focus, "routes": routes, "children": children, "partial": partial,
            "policy": policy, "feedback": feedback}
