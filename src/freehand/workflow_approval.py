"""Local approval policy for a fixed review graph. No model sees inputs during evaluation."""
import hashlib
import json
import re
import time

from freehand.workflow_executors import TaskError


def review_scope(tid, project, data, cfg):
    plan = data["workflow"]
    if (plan["id"] != "code-review" or plan["version"] != 1 or plan["max_depth"] != 2
            or len(plan["nodes"]) != 3):
        raise TaskError("Unsupported review scope.", 409)
    # Bind the resolved destination without persisting connection settings in the audit log.
    encoded = json.dumps([tid, project, data, cfg], sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def matches_review(goal, materials):
    # Only explicit review-only requests with patch evidence can bypass manual confirmation.
    intent = re.fullmatch(
        r"(?:please )?(?:review|check) (?:the |this |these )?(?:current |sample |code )?"
        r"(?:diff|patch|changes?|code)(?: and cite evidence for each finding)?[.!]?"
        r"|请?(?:审查|审核|评审|检查)(?:当前|这次|本次)?(?:的)?(?:代码)?(?:改动|变更|补丁|代码)"
        r"(?:，为每项发现提供证据)?[。！]?", goal, re.I)
    return bool(intent and materials.startswith("diff --git ")
                and re.search(r"(?m)^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@", materials)
                and re.search(r"(?m)^[+-](?![+-]{2}).", materials))


def uses_tools(data):
    return any(route["executor"] != "model" for route in data.get("bindings", {}).values())


def initial_decision(data):
    mode = data["approval"]
    if mode == "full":
        return "approved", "user", "full"
    if mode == "auto":
        if uses_tools(data):
            return "pending", "policy", "uncertain"
        try:
            if matches_review(data["goal"], data["materials"]):
                return "approved", "policy", "matched"
        except Exception:
            return "pending", "policy", "unavailable"
        return "pending", "policy", "uncertain"
    return "pending", "user", "ask"


def audit(scope, decision, actor, reason, tools):
    return {"scope": scope, "decision": decision, "actor": actor, "reason": reason, "time": time.time(),
            "node": "lead", "action": "code-review", "attempt": 1, "tools": tools}
