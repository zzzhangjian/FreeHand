"""Run-local executor reservations. An agent invocation may contain many provider requests."""
from collections import Counter
from threading import Lock

from freehand.workflow_executors import TOOL_TIMEOUT, TaskError


DEFAULTS = {"calls": 16, "parallel": 2, "seconds": TOOL_TIMEOUT, "revisions": 1, "depth": 3, "nodes": 8}


def limits_for(plan, raw):
    if not isinstance(raw, dict) or raw.keys() - DEFAULTS.keys():
        raise TaskError("Unsupported workflow limits. Strict monetary caps are unavailable.")
    limits = {**DEFAULTS, **raw}
    for name, maximum in DEFAULTS.items():
        value = limits[name]
        minimum = 0 if name == "revisions" else 1
        if type(value) is not int or not minimum <= value <= maximum:
            raise TaskError(f"Set {name} between {minimum} and {maximum}.")
    if plan["max_depth"] > limits["depth"] or len(plan["nodes"]) > limits["nodes"]:
        raise TaskError("The template exceeds the selected depth or node limit.", 409)
    return limits


class CallBudget:
    def __init__(self, limit):
        self.lock = Lock()
        self.limit = limit
        self.held = Counter()
        self.used = Counter()

    def reserve(self, parent, count=1):
        with self.lock:
            if count < 1 or sum(self.used.values()) + sum(self.held.values()) + count > self.limit:
                raise TaskError("Workflow call limit reached.", 409)
            self.held[parent] += count

    def settle(self, parent, count=1, *, started):
        with self.lock:
            if count < 1 or self.held[parent] < count:
                raise ValueError("No matching workflow reservation")
            self.held[parent] -= count
            if started:
                self.used[parent] += count
