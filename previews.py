"""Short-lived local preview handles. No URL is interpreted as a file path."""
from contextlib import contextmanager
from dataclasses import dataclass
import shutil
from threading import Lock
import time
from typing import BinaryIO
from uuid import uuid4

from render import MIB, RESERVE
from sequence import Unsupported

MAX_PREVIEWS = 4
MAX_BYTES = 1024 * MIB
IDLE_SECONDS = 600
UNCLAIMED_SECONDS = 30


@dataclass
class Preview:
    file: BinaryIO
    size: int
    expires: float
    readers: int = 0
    retired: bool = False


class PreviewPool:
    def __init__(self, root):
        self.root = root
        self.lock = Lock()
        self.items = {}
        self.closed = False

    def _retire(self, url):
        entry = self.items.get(url)
        if entry:
            entry.retired = True
            if not entry.readers:
                entry.file.close()
                del self.items[url]

    def _expire(self):
        now = time.monotonic()
        for url, entry in list(self.items.items()):
            if not entry.readers and entry.expires <= now:
                self._retire(url)

    def expire(self):
        with self.lock:
            self._expire()

    def _remaining(self):
        self._expire()
        if self.closed or len(self.items) >= MAX_PREVIEWS:
            raise Unsupported("通し再生の上限です。開いている通し再生を閉じてください。",
                              english="Preview limit reached. Close an open preview.")
        return MAX_BYTES - sum(item.size for item in self.items.values())

    def budget(self):
        with self.lock:
            available = min(self._remaining(), shutil.disk_usage(self.root).free - RESERVE)
            if available < MIB:
                raise Unsupported("通し再生用の容量不足です。ほかの再生を閉じるか空きを確保してください。",
                                  english="Insufficient preview space. Close other previews or free up disk space.")
            return available

    def register(self, path, rev, height):
        with self.lock:
            size = path.stat().st_size
            if not 0 < size <= self._remaining() or shutil.disk_usage(self.root).free < RESERVE:
                raise Unsupported("通し再生用の容量が不足しています。",
                                  english="Not enough space for the preview.")
            url = f"/preview/{uuid4().hex}/{rev}/{height}.mp4"
            # On macOS the render directory can now be removed. Only this
            # descriptor keeps the temporary movie alive until close or process exit.
            self.items[url] = Preview(path.open("rb"), size, time.monotonic() + UNCLAIMED_SECONDS)
            return {"url": url, "rev": rev, "height": height, "bytes": size}

    @contextmanager
    def stream(self, url):
        with self.lock:
            self._expire()
            entry = self.items.get(url)
            if entry and not entry.retired:
                entry.readers += 1
            else:
                entry = None
        try:
            yield entry.file.fileno() if entry else None
        finally:
            if entry:
                with self.lock:
                    entry.readers -= 1
                    if entry.retired:
                        self._retire(url)
                    else:
                        entry.expires = time.monotonic() + IDLE_SECONDS

    def release(self, url):
        with self.lock:
            self._retire(url)

    def close(self):
        with self.lock:
            self.closed = True
            for url in list(self.items):
                self._retire(url)
