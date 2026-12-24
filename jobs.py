"""One-shot cancellation for a single render, scoped to this server."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
import subprocess
from threading import Event, Lock
import time
from uuid import uuid4

from sequence import Unsupported

current_job = ContextVar("render_job", default=None)


def progress(stage, completed, total):
    job = current_job.get()
    if job is not None:
        job.update(stage, completed, total)


class Cancelled(Exception):
    pass


class RenderJob:
    def __init__(self, operation):
        self.operation = operation
        self.lock = Lock()
        self.state = "prepared"
        self.progress = {"stage": "waiting", "completed": 0, "total": 0}
        self.expires = time.monotonic() + 60
        self.done = Event()

    def cancel(self):
        with self.lock:
            if self.state == "prepared":
                self.state = "cancelled"
            elif self.state == "running":
                self.state = "stopping"
            return self.state

    def check(self):
        with self.lock:
            if self.state == "stopping":
                raise Cancelled()

    def update(self, stage, completed, total):
        with self.lock:
            if self.state == "stopping":
                raise Cancelled()
            self.progress = {"stage": stage, "completed": completed, "total": total}

    def snapshot(self):
        with self.lock:
            return {"status": self.state, **self.progress}

    @contextmanager
    def active(self, operation):
        with self.lock:
            if operation != self.operation:
                raise Unsupported("生成操作が一致しません。",
                                  english="The render operation does not match.")
            if self.state == "cancelled":
                raise Cancelled()
            if self.state != "prepared":
                raise Unsupported("使用済みの生成操作です。",
                                  english="This render request has already been used.")
            self.state = "running"
            self.expires = float("inf")
        token = current_job.set(self)
        try:
            yield
        except Cancelled:
            with self.lock:
                self.state = "cancelled"
            raise
        finally:
            current_job.reset(token)
            with self.lock:
                if self.state in ("running", "stopping"):
                    self.state = "failed"
                self.expires = time.monotonic() + 60
                self.done.set()

    def execute(self, args, cwd, timeout):
        self.check()
        reporting = "-progress" in args
        if reporting:
            base = self.snapshot()
        deadline = time.monotonic() + timeout
        with subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
            try:
                while True:
                    self.check()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(args, timeout)
                    try:
                        output, _ = child.communicate(timeout=min(remaining, 0.1))
                        break
                    except subprocess.TimeoutExpired as exc:
                        # communicate() retains stdout between calls, including the last complete record.
                        if reporting and exc.output:
                            frames = re.findall(rb"(?m)^frame=(\d+)\r?\n", exc.output[-2048:])
                            if frames:
                                count = min(base["total"], base["completed"] + int(frames[-1]))
                                self.update(base["stage"], count, base["total"])
                self.check()
                if child.returncode:
                    raise subprocess.CalledProcessError(child.returncode, args)
                return output
            finally:
                # Only this call owns the child. Never look up processes by name or group.
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()


@contextmanager
def committing(state):
    job = current_job.get()
    if job is None:
        yield
        return
    # The cancellation decision and the irreversible link/registration are atomic.
    with job.lock:
        if job.state == "stopping":
            raise Cancelled()
        yield
        job.state = state


class RenderJobs:
    def __init__(self):
        self.lock = Lock()
        self.items = {}
        self.closed = False

    def prepare(self, operation):
        with self.lock:
            now = time.monotonic()
            self.items = {k: v for k, v in self.items.items() if v.expires > now}
            if self.closed or len(self.items) >= 64:
                raise Unsupported("生成準備が混み合っています。少し待ってください。",
                                  english="The render queue is full. Wait a moment and try again.")
            key = uuid4().hex
            self.items[key] = RenderJob(operation)
            return key

    def find(self, key):
        with self.lock:
            job = self.items.get(key)
            if not job or job.expires <= time.monotonic():
                raise Unsupported("この生成操作は無効か期限切れです。",
                                  english="The render request is invalid or has expired.")
            return job

    def close(self):
        with self.lock:
            self.closed = True
            jobs = list(self.items.values())
        for job in jobs:
            if job.cancel() == "stopping":
                job.done.wait(3)
