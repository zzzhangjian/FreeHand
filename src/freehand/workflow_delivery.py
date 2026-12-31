"""Materialize approved commits and candidate patches without touching the user's checkout or index."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess

from freehand.workbench import GIT, READ_ONLY, WorkbenchError, read_git
from freehand.workflow_executors import TaskError


def base_commit(project):
    try:
        if read_git(project, "rev-parse", "--show-prefix").strip():
            raise TaskError("Choose the Git repository root for feature delivery.", 409)
        return read_git(project, "rev-parse", "--verify", "HEAD^{commit}").strip()
    except WorkbenchError:
        raise TaskError("Feature delivery requires a Git project with a committed base.", 409) from None


class Delivery:
    def __init__(self, project: Path, folder: Path, commit: str):
        self.project, self.folder, self.commit = project, folder, commit
        self.base = self.current = None
        self.version = 0
        self.artifact = {}
        self.files = []
        self.validators = {}

    def checkout(self, patch=None):
        # Keep the index and any new Git objects outside both the original and the agent's work directory.
        root = self.folder / f"index-{self.version}"
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        tree = self.folder / f"v{self.version}"
        tree.mkdir(mode=0o700, parents=True, exist_ok=False)
        objects = read_git(self.project, "rev-parse", "--path-format=absolute", "--git-path", "objects").strip()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=objects, GIT_NO_LAZY_FETCH="1")

        def git(*args, data=b""):
            try:
                proc = subprocess.run([*GIT, *READ_ONLY, "-c", "core.symlinks=false", *args],
                                      cwd=root, input=data, capture_output=True, env=env, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                raise TaskError("Could not prepare the isolated delivery workspace.") from None
            if proc.returncode:
                raise TaskError("Cannot materialize the selected commit or apply the proposed patch.")
            return proc.stdout

        fmt = "sha256" if len(self.commit) == 64 else "sha1"
        git("init", "--quiet", "--template=", f"--object-format={fmt}")
        git("read-tree", self.commit)
        if patch is not None:
            git("apply", "--cached", "--whitespace=nowarn", "-", data=patch.encode())
            changes = git("diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", self.commit).split(b"\0")
            if not changes[0] or any(line.split()[1] not in (b"100644", b"100755")
                                     or line.split()[-1] not in (b"A", b"M") for line in changes[:-1:2]):
                raise TaskError("Delivery patches must add or modify regular files.")
            git("diff", "--cached", "--check", self.commit)
            self.files = []
            self.file_count = len(changes) // 2
            if len(changes) <= 33:
                for raw, name in zip(changes[:-1:2], changes[1::2]):
                    mode, target, old, new, action = raw.decode("ascii").split()
                    path = name.decode("utf-8", "replace")
                    self.files.append({"path": path, "before": None if action == "A" else old, "after": new,
                                       "supported": name == path.encode() and target == (
                                           "100644" if action == "A" else mode[1:])})
        work = f"--work-tree={tree}"
        git(work, "checkout-index", "--all", "--index")

        def validate():
            try:
                git(work, "diff-files", "--quiet", "--ignore-submodules=all")
                if git(work, "ls-files", "--others", "-z"):
                    raise TaskError("Unexpected files.")
            except TaskError:
                raise TaskError("The isolated workspace changed. Its verification is no longer valid.") from None

        self.validators[tree] = validate
        return tree

    def workspace(self, key):
        if self.base is None:
            self.base = self.checkout()
        tree = self.base if key in ("requirements", "implement") else self.current or self.base
        self.validators[tree]()
        return tree

    def apply(self, text):
        patch = text.strip("\r\n")
        if patch.startswith(("```diff\n", "```patch\n")) and patch.endswith("\n```"):
            patch = patch.split("\n", 1)[1][:-4]
        if not patch.startswith("diff --git ") or "GIT binary patch" in patch:
            raise TaskError("The developer must return a unified text patch.")
        patch += "\n"
        self.version += 1
        self.current = self.checkout(patch)
        digest = hashlib.sha256(patch.encode()).hexdigest()
        self.artifact = {"base": self.commit, "version": self.version, "sha256": digest,
                         "workspace": str(self.current), "checks": ["git apply --cached", "git diff --cached --check"]}
        return patch
