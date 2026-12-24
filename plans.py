"""Local v1 plan storage. All writers must use save() or restore()."""
import fcntl
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time


class MissingPlan(OSError):
    """History exists but the current generation cannot be established."""


class Conflict(Exception):
    def __init__(self, rev):
        self.rev = rev


def revision(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid revision")
    return value


def seconds(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid time")
    return value


def validate(plan):
    if not isinstance(plan, dict) or type(plan.get("version")) is not int or plan["version"] != 1:
        raise ValueError("Expected v1")
    revision(plan.get("rev"))
    if not isinstance(plan.get("clips"), dict):
        raise ValueError("Missing clips")
    for clip in plan["clips"].values():
        if not isinstance(clip, dict):
            raise ValueError("Invalid clip")
        for field in ("ranges", "marks"):
            items = clip.get(field, [])
            if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
                raise ValueError("Invalid clip entries")
        for item in clip.get("ranges", []):
            if seconds(item.get("in")) >= seconds(item.get("out")):
                raise ValueError("Empty range")
        for mark in clip.get("marks", []):
            seconds(mark.get("t"))
            if mark.get("kind") == "字" and not isinstance(mark.get("text"), str):
                raise ValueError("Invalid subtitle")
    return plan


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate key")
    return obj


def decode(data):
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    # Also reject non-finite numbers in fields this version does not interpret.
    encode(obj)
    return obj


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")


def atomic_write(path, data):
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class PlanStore:
    def __init__(self, workspace):
        self.root = Path(workspace).resolve(strict=True)
        self.path = self.root / "plan.json"
        self.history = self.root / "plan-history"

    def _check_history(self):
        if self.history.is_symlink():
            raise OSError("Invalid history folder")

    def load(self):
        if self.path.is_symlink():
            raise OSError("Invalid plan path")
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            if not self.root.is_dir():
                raise
            if self.revisions():
                raise MissingPlan()
            return {"version": 1, "rev": 0, "clips": {}}
        plan = validate(decode(data))
        if plan["rev"] == 0 and self.revisions():
            raise MissingPlan()
        return plan

    def revisions(self):
        self._check_history()
        if not self.history.exists():
            return []
        return sorted((int(p.stem) for p in self.history.iterdir()
                       if re.fullmatch(r"(0|[1-9][0-9]*)\.json", p.name)
                       and not p.is_symlink() and p.is_file()), reverse=True)

    def _snapshot(self, rev):
        path = self.history / f"{revision(rev)}.json"
        if path.is_symlink():
            raise OSError("Invalid snapshot path")
        return path

    def save(self, plan):
        validate(plan)
        return self._commit(plan["rev"], plan=plan)

    def restore(self, target, expected):
        return self._commit(revision(expected), target=revision(target))

    def _commit(self, expected, *, plan=None, target=None):
        self._check_history()
        self.history.mkdir(mode=0o700, exist_ok=True)
        # Lock a stable inode: plan.json itself is replaced on each commit.
        fd = os.open(self.history / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = self.load()
            rev = current["rev"]
            if expected != rev:
                raise Conflict(rev)
            if max(self.revisions(), default=0) > rev:
                raise MissingPlan()
            if target is not None:
                if target >= rev:
                    raise ValueError("Expected an older revision")
                plan = validate(decode(self._snapshot(target).read_bytes()))
                if plan["rev"] != target:
                    raise ValueError("Wrong snapshot revision")

            saved = dict(plan, rev=rev + 1, saved_at=time.strftime("%Y-%m-%d %H:%M:%S"))
            payload = encode(saved)
            backup = self._snapshot(rev)
            new_snapshot = not backup.exists()
            if not new_snapshot:
                # A failed replace may already have saved this revision.
                if encode(decode(backup.read_bytes())) != encode(current):
                    raise OSError("Conflicting history")
            else:
                atomic_write(backup, encode(current))
            try:
                atomic_write(self.path, payload)
            except OSError:
                # Only this writer's first pre-commit backup can be rolled back.
                # After a crash, an orphan snapshot always blocks initialization.
                if rev == 0 and new_snapshot:
                    backup.unlink()
                raise
            return saved
