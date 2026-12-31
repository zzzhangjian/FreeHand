"""Explicit routing permissions for a two-contributor plan."""
from threading import Event, Lock

from freehand.workflow_executors import TaskError

ROLES = ("first", "second")


def compatible(source, target):
    # M1 shell adapters can narrow to file readers. A file reader cannot acquire shell access.
    readers = ("claude", "pi", "opencode")
    return (target in ("model", source)
            or target in readers and source in (*readers, "codex"))


def validate_routes(data, policy, routes):
    if not isinstance(policy, dict) or policy.keys() - {"review", "locks", "children", "fallback"}:
        raise TaskError("Invalid routing policy.")
    locks = policy.get("locks", [])
    if (type(policy.get("review", False)) is not bool or not isinstance(locks, list)
            or any(key not in ROLES for key in locks)):
        raise TaskError("Invalid plan review or role lock.")
    bindings = data["bindings"]
    for role in ROLES:
        target = routes[role]
        if target not in bindings or (role in locks and target != role):
            raise TaskError("Cannot change a locked or unknown assignment.", 409)
        for field in ("children", "fallback"):
            choices = policy.get(field, {})
            if not isinstance(choices, dict) or choices.keys() - set(ROLES):
                raise TaskError("Invalid routing targets.")
            if role not in choices:
                continue
            dest = choices[role]
            if not isinstance(dest, str) or dest not in bindings:
                raise TaskError("Choose an existing executor.")
            if field == "children" and role not in data.get("delegates", []):
                raise TaskError("Delegation is disabled for this role.")
            if field == "fallback" and (role in locks or bindings[dest] == bindings[target]):
                raise TaskError("A fallback requires an unlocked role and a different executor.", 409)
            sources = [target]
            if field == "children" and isinstance(policy.get("fallback"), dict):
                sources.append(policy["fallback"].get(role, target))
            for source in sources:
                if (not isinstance(source, str) or source not in bindings or
                        not compatible(bindings[source]["executor"], bindings[dest]["executor"])):
                    raise TaskError("A child or fallback cannot expand its parent's tool permissions.", 409)


class Routing:
    def __init__(self, data, log):
        self.data, self.log = data, log
        self.policy = data.get("routing", {})
        self.routes = {key: key for key in ROLES}
        self.lock, self.ready = Lock(), Event()
        self.pending = False
        self.retried = set()

    def checkpoint(self, focus):
        if not self.policy.get("review"):
            return
        with self.lock:
            self.log({"version": 1, "focus": dict(focus), "routes": self.routes.copy()})
            self.pending = True
        self.ready.wait()
        if hasattr(self, "accepted"):
            focus.update(self.accepted["focus"])

    def approve(self, body):
        with self.lock:
            if not self.pending or self.ready.is_set():
                if getattr(self, "accepted", None) == body:
                    return
                raise TaskError("Plan version no longer pending.", 409)
            if set(body) != {"version", "focus", "routes"} or type(body["version"]) is not int or body["version"] != 1:
                raise TaskError("Invalid plan revision.", 409)
            focus, routes = body["focus"], body["routes"]
            if any(not isinstance(v, dict) or set(v) != set(ROLES) for v in (focus, routes)):
                raise TaskError("Both contributors are required.")
            if any(not isinstance(v, str) or not 0 < len(v.strip()) <= 1000 for v in focus.values()):
                raise TaskError("Enter an assignment of up to 1000 characters.")
            if any(not isinstance(v, str) for v in routes.values()):
                raise TaskError("Invalid route.")
            validate_routes(self.data, self.policy, routes)
            self.log({**body, "version": 2, "actor": "user"})
            self.accepted = body
            self.routes.update(routes)
            self.ready.set()

    def child(self, parent):
        return self.policy.get("children", {}).get(parent, self.routes[parent])

    def reassign(self, role):
        target = self.policy.get("fallback", {}).get(role)
        if not target or role in self.retried:
            return False
        self.log({"role": role, "from": self.routes[role], "to": target, "actor": "fallback"})
        self.routes[role] = target
        self.retried.add(role)
        return True
