"""Review one proposed text edit at a time without giving a CLI project write access."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid

from freehand import session
from freehand.workflow_executors import TaskError

LIMIT = 1_000_000
SUPPORTED = os.name == "posix" and hasattr(os, "O_NOFOLLOW")


def trusted(root):
    if not SUPPORTED or not root or Path(root).resolve() != Path(root) or session.trust(Path(root)) is not True:
        raise TaskError("Choose a trusted project to review changes.", 409)


def validate_path(path):
    if not isinstance(path, str) or not all(re.fullmatch(r"[\w@+-][\w. @+-]*", part)
                                            and not part.endswith((" ", ".")) for part in path.split("/")):
        raise TaskError("Use project-relative paths without hidden files or traversal.")


def parse(output):
    text = output.strip()
    if text.startswith("```json\n") and text.endswith("\n```"):
        text = text[8:-4]
    try:
        edits = json.loads(text)
    except (ValueError, RecursionError):
        edits = None
    if not isinstance(edits, list) or not 1 <= len(edits) <= 16:
        raise TaskError("Expected a JSON array of 1–16 file edits.")
    seen = set()
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"path", "old", "new"}:
            raise TaskError("Each edit needs path, old and new.")
        path, old, new = edit["path"], edit["old"], edit["new"]
        validate_path(path)
        if path.casefold() in seen:
            raise TaskError("Use one edit per file.")
        seen.add(path.casefold())
        controls = r"[\x00-\x08\x0b-\x1f\ud800-\udfff\u202a-\u202e\u2066-\u2069]"
        if not all(isinstance(s, str) and not re.search(controls, s) for s in (old, new)) or old == new:
            raise TaskError("Expected different plain text values.")
    return edits


@contextmanager
def directory(root, path):
    # Resolve every component relative to an open directory, including the project itself.
    parts = (Path(root) / path).parts
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(parts[0], flags)
    try:
        for part in parts[1:-1]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, parts[-1]
    finally:
        os.close(fd)


def snapshot(fd, name):
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None, None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
        raise TaskError("Expected a regular text file under 1 MB.", 409)
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        raw = stream.read(LIMIT + 1)
        if os.fstat(stream.fileno()).st_ino != info.st_ino or len(raw) != info.st_size or b"\0" in raw:
            raise TaskError("File changed or is not text.", 409)
    return raw.decode("utf-8"), info


def identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, info.st_ctime_ns) if info else None


def write(fd, name, content, before):
    temp = ".workfreehand-" + uuid.uuid4().hex
    handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    moved = False
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content.encode())
            if before[1]:
                os.fchmod(stream.fileno(), before[1].st_mode & 0o777)
        if before[1] is None:
            os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        else:
            latest, info = snapshot(fd, name)
            if latest != before[0] or not info or identity(info) != identity(before[1]):
                raise TaskError("File changed. Preview again.", 409)
            os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
            moved = True
    finally:
        if not moved:
            os.unlink(temp, dir_fd=fd)


def review(root, edit, expected=None, *, whole=False, create=False):
    path, old, new = edit["path"], edit["old"], edit["new"]
    try:
        with directory(root, path) as (fd, name):
            before = snapshot(fd, name)
            source, info = before
            if whole and ((source is None) != create or (source or "") != old):
                raise TaskError("File changed. Preview again.", 409)
            if not whole and (source is None) != (old == ""):
                raise TaskError("An empty old value is only for new files.", 409)
            if not whole and source is not None and (source.count(old) != 1 or source.find(old) != source.rfind(old)):
                raise TaskError("The original text must match exactly once.", 409)
            start = source.index(old) if source else 0
            content = source.replace(old, new, 1) if source else new
            if not content.strip() or len(content.encode()) > LIMIT:
                raise TaskError("Cannot empty a file or exceed 1 MB.")
            version = hashlib.sha256(json.dumps([root, edit, source, identity(info)]).encode()).hexdigest()
            if expected is not None:
                if expected != version:
                    raise TaskError("File changed. Preview again.", 409)
                write(fd, name, content, before)
            if whole:
                start, old, new = changed_lines(old, new)
            return {"path": path, "old": old, "new": new, "version": version,
                    "line": start + 1 if whole else (source or "").count("\n", 0, start) + 1}
    except (OSError, UnicodeError):
        raise TaskError("Check file permissions, UTF-8 encoding and parent directories.", 409) from None


def changed_lines(old, new):
    before, after = old.splitlines(True), new.splitlines(True)
    start = 0
    while start < min(len(before), len(after)) and before[start] == after[start]:
        start += 1
    while min(len(before), len(after)) > start and before[-1] == after[-1]:
        before.pop()
        after.pop()
    return start, "".join(before[start:]), "".join(after[start:])


def blob_id(text, sample):
    if text is None:
        return None
    data = text.encode("utf-8")
    return hashlib.new("sha256" if len(sample) == 64 else "sha1", b"blob %d\0" % len(data) + data).hexdigest()


def delivery_review(root, workspace, entry, expected=None):
    """Match both files to the Git index verified by the final review, including on approval."""
    path = entry["path"]
    if not entry["supported"]:
        raise TaskError("Cannot apply file mode or encoding changes.", 409)
    validate_path(path)
    try:
        with directory(workspace, path) as (fd, name):
            new, _ = snapshot(fd, name)
        with directory(root, path) as (fd, name):
            old, _ = snapshot(fd, name)
    except (OSError, UnicodeError):
        raise TaskError("Check file permissions, UTF-8 encoding and parent directories.", 409) from None
    if blob_id(new, entry["after"]) != entry["after"]:
        raise TaskError("The reviewed workspace changed. Run the workflow again.", 409)
    if blob_id(old, entry["after"]) != entry["before"]:
        raise TaskError("Local changes detected. The project file was not overwritten.", 409)
    edit = parse(json.dumps([{"path": path, "old": old or "", "new": new}]))[0]
    return review(root, edit, expected, whole=True, create=old is None)
