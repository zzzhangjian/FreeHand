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
        self.permissions = Permissions(data, log)
        self.version = 1
        self.editing = False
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

    def propose(self, body, generate):
        with self.lock:
            if not self.pending or self.ready.is_set() or self.editing:
                raise TaskError("Plan version no longer pending.", 409)
            text = body.get("instruction")
            if not isinstance(text, str) or not 0 < len(text.strip()) <= 2000:
                raise TaskError("Enter a change of up to 2000 characters.")
            draft = {k: v for k, v in body.items() if k != "instruction"}
            self.validate(draft)
            self.editing = True
        try:
            proposal = generate(text, draft)
            with self.lock:
                if self.ready.is_set() or not isinstance(proposal, dict):
                    raise TaskError("No valid proposal returned.", 409)
                updated = {**proposal, "version": self.version}
                self.validate(updated)
                updated["version"] += 1
                self.log({**updated, "instruction": text, "proposal": True})
                self.version += 1
                return updated
        finally:
            with self.lock:
                self.editing = False

    def approve(self, body):
        with self.lock:
            if not self.pending or self.ready.is_set():
                if getattr(self, "accepted", None) == body:
                    return
                raise TaskError("Plan version no longer pending.", 409)
            if self.editing:
                raise TaskError("Plan modification in progress.", 409)
            self.validate(body)
            self.log({**body, "version": self.version + 1, "actor": "user"})
            self.accepted = body
            self.routes.update(body["routes"])
            self.ready.set()

    def validate(self, body):
        if (set(body) != {"version", "focus", "routes"} or type(body["version"]) is not int
                or body["version"] != self.version):
            raise TaskError("Invalid plan revision.", 409)
        focus, routes = body["focus"], body["routes"]
        if any(not isinstance(v, dict) or set(v) != set(ROLES) for v in (focus, routes)):
            raise TaskError("Both contributors are required.")
        if any(not isinstance(v, str) or not 0 < len(v.strip()) <= 1000 for v in focus.values()):
            raise TaskError("Enter an assignment of up to 1000 characters.")
        if any(not isinstance(v, str) for v in routes.values()):
            raise TaskError("Invalid route.")
        validate_routes(self.data, self.policy, routes)

    def child(self, parent):
        return self.policy.get("children", {}).get(parent, self.routes[parent])

    def reassign(self, role):
        target = self.policy.get("fallback", {}).get(role)
        if not target or role in self.retried or not self.permissions.fallback:
            return False
        self.log({"role": role, "from": self.routes[role], "to": target, "actor": "fallback"})
        self.routes[role] = target
        self.retried.add(role)
        return True


class Permissions:
    """A change applies to new dispatches. It cannot broaden the originally approved scope."""

    def __init__(self, data, log):
        self.data, self.log = data, log
        self.lock = Lock()
        self.version = 0
        self.level = data["approval"]
        self.delegation = self.fallback = True
        self.waiters = {}
        self.serial = 0

    def change(self, body):
        with self.lock:
            if type(body.get("version")) is not int or body["version"] != self.version:
                raise TaskError("Stale permissions.", 409)
            if set(body) == {"version", "allow"}:
                key = body["allow"]
                if type(key) is not int or key not in self.waiters:
                    raise TaskError("This request is no longer pending.", 409)
                self.log({**body, "actor": "allow"})
                self.waiters.pop(key).set()
                return
            levels = ("ask", "auto", "full")
            if (set(body) != {"version", "level", "delegation", "fallback"} or body["level"] not in levels
                    or any(type(body[k]) is not bool for k in ("fallback", "delegation"))
                    or levels.index(body["level"]) > levels.index(self.data["approval"])):
                raise TaskError("Cannot exceed the initial approval.", 409)
            self.log({**body, "version": self.version + 1, "actor": "permissions"})
            self.version += 1
            self.level, self.delegation, self.fallback = body["level"], body["delegation"], body["fallback"]
            self.wake()

    def wake(self):
        for event in self.waiters.values():
            event.set()
        self.waiters.clear()

    def authorize(self, key, route, phase, delegated, reassigned, cancelled):
        approved = None
        while True:
            with self.lock:
                if cancelled.is_set():
                    return
                if (delegated and not self.delegation) or (reassigned and not self.fallback):
                    raise TaskError("Permission revoked for this workflow step.", 409)
                if not self.version or self.level == "full" or approved == self.version:
                    return
                binding = self.data.get("bindings", {}).get(route, self.data)
                if self.level == "auto" and binding["executor"] == "model" and not (delegated or reassigned):
                    return
                self.serial += 1
                event = Event()
                self.waiters[self.serial] = event
                approved = self.version
                self.log({"actor": "request", "version": self.version, "request": self.serial,
                          "node": key, "route": route, "phase": phase})
            event.wait()
