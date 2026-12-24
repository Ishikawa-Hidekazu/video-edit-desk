from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import tempfile
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import desk
from sample import sample
from sequence import Unsupported


class PreviewFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = sample(self.root, pending=False)
        self.server = desk.make_server(self.work)
        self.pool = self.server.previews
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, args=(0.025,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, data=None, method="GET", **headers):
        conn = HTTPConnection(*self.server.server_address, timeout=8)
        try:
            if data is not None:
                method = "POST"
                headers["Content-Type"] = "application/json"
                data = json.dumps(data)
            conn.request(method, path, data, headers)
            resp = conn.getresponse()
            self.assertEqual(resp.headers["Cache-Control"], "no-store")
            return resp.status, resp.headers, resp.read()
        finally:
            conn.close()

    def open(self, height=540, rev=1):
        status, headers, raw = self.request("/api/preview/open", {"rev": rev, "height": height})
        self.assertEqual(status, 200, raw)
        ticket = json.loads(raw)
        self.assertEqual(set(ticket), {"url", "rev", "height", "bytes"})
        self.assertRegex(ticket["url"], rf"^/preview/[a-f0-9]{{32}}/{rev}/{height}\.mp4$")
        self.assertEqual((ticket["rev"], ticket["height"]), (rev, height))
        return ticket


class PreviewTests(PreviewFixture):
    def test_disconnect_source_and_reconnect(self):
        source = self.root / "source"
        gone = self.root / "offline"
        source.rename(gone)
        status, _, raw = self.request("/api/export", {"rev": 1})
        self.assertEqual(status, 422)
        self.assertIn("再接続", json.loads(raw)["message"])
        self.assertNotIn(str(self.root), raw.decode())
        self.assertFalse((self.work / "exports").exists())
        gone.rename(source)
        self.assertEqual(self.request("/api/export", {"rev": 1})[0], 200)

    def test_reject_invalid_font_without_disclosing_path(self):
        invalid = self.root / "broken.ttf"
        invalid.write_bytes(b"not a font")
        for bad in (invalid, self.root / "missing.ttf", self.root):
            with self.assertRaises(Unsupported) as error:
                desk.font_path(bad)
            self.assertNotIn(str(self.root), str(error.exception))
            self.assertIn("--font", str(error.exception))
        self.server.font = invalid
        for endpoint in ("index", "plan", "history"):
            self.assertNotIn(invalid.name, self.request("/api/" + endpoint)[2].decode())
        status, _, raw = self.request("/api/export", {"rev": 1})
        self.assertEqual(status, 422)
        self.assertNotIn(invalid.name, raw.decode())
        self.assertFalse((self.work / "exports").exists())

    @unittest.skipUnless(shutil.which("fc-scan") and desk.font_path().with_name("ヒラギノ角ゴシック W3.ttc").is_file(),
                         "Optional font and fc-scan required")
    def test_custom_font_used_for_preview_and_export(self):
        default = self.request(self.open()["url"])[2]
        chosen = desk.font_path(desk.font_path().with_name("ヒラギノ角ゴシック W3.ttc"))
        self.server.font = chosen
        self.assertNotIn(chosen.name, self.request("/api/index")[2].decode())
        custom = self.request(self.open()["url"])[2]
        self.assertNotEqual(default, custom)
        self.assertEqual(self.request("/api/export", {"rev": 1})[0], 200)
        self.assertEqual((self.work / "exports/rev-1.mp4").read_bytes(), custom)

    def test_legacy_and_ranges(self):
        locked = []
        original = desk.Handler.end_headers

        def observe(handler):
            locked.append(handler.server.render_lock.locked())
            original(handler)

        with patch.object(desk.Handler, "end_headers", observe):
            status, headers, expected = self.request("/api/preview", {"rev": 1})
            self.assertFalse(self.pool.items)
            ticket = self.open()
        self.assertEqual(locked, [False, False])
        self.assertEqual((status, headers["Content-Type"]), (200, "video/mp4"))
        url = ticket["url"]
        self.assertEqual(ticket["bytes"], len(expected))
        status, head, raw = self.request(url, method="HEAD")
        self.assertEqual((status, head["Accept-Ranges"], int(head["Content-Length"]), raw),
                         (200, "bytes", len(expected), b""))
        self.assertEqual(self.request(url)[2], expected)
        for spec, lo, hi in (("0-10", 0, 11), ("500-799", 500, 800), ("-31", len(expected)-31, len(expected)),
                             ("45-", 45, len(expected)), ("2-5", 2, 6)):
            status, headers, raw = self.request(url, Range="bytes="+spec)
            self.assertEqual((status, raw), (206, expected[lo:hi]))
            self.assertEqual(headers["Content-Range"], f"bytes {lo}-{hi-1}/{len(expected)}")
        status, headers, raw = self.request(url, method="HEAD", Range="bytes=10-19")
        self.assertEqual((status, headers["Content-Length"], raw), (206, "10", b""))
        for bad in ("-0", "1-0", "0-3,6-7", f"{len(expected)}-"):
            status, headers, raw = self.request(url, Range="bytes="+bad)
            self.assertEqual((status, headers["Content-Range"], raw), (416, f"bytes */{len(expected)}", b""))
        for bad in (url + "/../plan.json", url.replace("/1/", "/2/"), url.replace("/540.mp4", "/1080.mp4")):
            self.assertEqual(self.request(bad)[0], 404)
        for headers in ({"Origin": "https://example.invalid"}, {"Host": "example.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.request(url, **headers)[0], 403)
            self.assertEqual(self.request("/api/preview/close", {"url": url}, **headers)[0], 403)
        self.assertEqual(self.request("/api/preview/open", {"rev": 1, "file": "source"})[0], 422)
        self.assertFalse(list(self.work.rglob("render.mp4")))

    def test_two_viewers_and_revision_change(self):
        first = self.open()["url"]
        second = self.open()["url"]
        self.assertNotEqual(first, second)
        payload = self.request(first)[2]
        plan = self.server.store.load()
        plan["note"] = "new"
        self.server.store.save(plan)
        self.assertEqual(self.request("/api/preview/open", {"rev": 1})[0], 409)
        hd = self.open(height=1080, rev=2)["url"]
        self.assertNotEqual(self.request(hd)[2], payload)
        for _ in range(2):
            self.assertEqual(self.request("/api/preview/close", {"url": first})[0], 200)
        self.assertEqual(self.request(first)[0], 404)
        self.assertEqual(self.request(second)[2], payload)
        self.assertEqual(self.request("/api/export", {"rev": 2})[0], 200)
        output = self.work / "exports" / "rev-2.mp4"
        self.pool.close()
        self.assertEqual(output.read_bytes(), payload)
        self.assertTrue((self.root / "source" / "A.mp4").is_file())
        self.assertFalse(self.pool.items)

    def test_readers_expiry_and_shutdown(self):
        path = self.root / "fixture.mp4"
        payload = bytes(range(251)) * 2048
        path.write_bytes(payload)
        url = self.pool.register(path, 1, 540)["url"]
        entry = self.pool.items[url]
        path.unlink()

        def fetch(lo):
            return self.request(url, Range=f"bytes={lo}-{lo+179999}")[2]

        starts = (0, 203000, 12000, 270000)
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(list(pool.map(fetch, starts)), [payload[i:i+180000] for i in starts])
        with self.pool.stream(url) as fd:
            entry.expires = 0
            self.pool.expire()
            self.assertFalse(entry.file.closed)
            self.pool.release(url)
            self.assertEqual(self.request(url)[0], 404)
            self.assertEqual(os.pread(fd, 10, 123), payload[123:133])
        self.assertTrue(entry.file.closed)
        self.assertFalse(self.pool.items)
        path.write_bytes(payload)
        for cleanup in ("expiry", "shutdown"):
            url = self.pool.register(path, 2, 540)["url"]
            entry = self.pool.items[url]
            if cleanup == "expiry":
                entry.expires = 0
                self.pool.expire()
            else:
                self.server.shutdown()
                self.server.server_close()
            self.assertTrue(entry.file.closed)
            self.assertFalse(self.pool.items)

    def test_disconnect_releases_reader_and_allows_resume(self):
        path = self.root / "large.mp4"
        with path.open("wb") as f:
            f.truncate(16 * 1024**2)
        url = self.pool.register(path, 1, 540)["url"]
        entry = self.pool.items[url]
        path.unlink()
        exited = Event()
        original = desk.Handler.get

        def observed(handler, request):
            try:
                return original(handler, request)
            finally:
                exited.set()

        with patch.object(desk.Handler, "get", observed):
            conn = HTTPConnection(*self.server.server_address, timeout=5)
            try:
                conn.request("GET", url, headers={"Range": "bytes=0-"})
                with conn.getresponse() as resp:
                    self.assertEqual(resp.status, 206)
                    self.assertEqual(resp.read(32), bytes(32))
            finally:
                conn.close()
            self.assertTrue(exited.wait(4))
        self.assertEqual(entry.readers, 0)
        status, _, data = self.request(url, Range="bytes=32-63")
        self.assertEqual((status, data), (206, bytes(32)))
        self.pool.release(url)
        self.assertTrue(entry.file.closed)

    def test_resource_limits_and_recovery(self):
        path = self.root / "fixture.mp4"
        path.write_bytes(b"test")
        original = set(self.work.rglob("*"))
        with patch("previews.shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            self.assertEqual(self.request("/api/preview/open", {"rev": 1})[0], 422)
        with patch("previews.MAX_BYTES", 6):
            url = self.pool.register(path, 1, 540)["url"]
            with self.assertRaises(Unsupported):
                self.pool.register(path, 1, 540)
            self.pool.release(url)
        with patch("previews.MAX_PREVIEWS", 1):
            url = self.pool.register(path, 1, 540)["url"]
            self.assertEqual(self.request("/api/preview/open", {"rev": 1})[0], 422)
            self.pool.release(url)
        with patch.object(self.pool, "register", side_effect=Unsupported("容量")):
            self.assertEqual(self.request("/api/preview/open", {"rev": 1})[0], 422)
        self.assertEqual(set(self.work.rglob("*")), original)
        self.assertFalse(self.pool.items)
        self.open()
        self.assertEqual(len(self.pool.items), 1)
