from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Barrier, Thread
import unittest

import desk


class APITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.name = "Sample 01.mp4"
        index = {"source_dir": "sample", "clips": [
            {"name": self.name, "dur": 4, "proxy": "proxy/Sample 01.mp4.mp4",
             "poster": "poster/Sample 01.mp4.jpg"}]}
        (self.root / "index.json").write_text(json.dumps(index))
        self.server = desk.make_server(self.root)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.empty = self.get("/api/plan")

    def request(self, path, body=None, **headers):
        conn = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            method = "GET" if body is None else "POST"
            if body is not None:
                headers.setdefault("Content-Type", "application/json")
                headers.setdefault("Origin", self.origin)
                body = json.dumps(body).encode()
            conn.request(method, path, body, headers)
            res = conn.getresponse()
            return res.status, res.read()
        finally:
            conn.close()

    def get(self, path):
        status, payload = self.request(path)
        self.assertEqual(status, 200)
        return json.loads(payload)

    def test_ui_and_plan_roundtrip_with_restore(self):
        for path in desk.ASSETS:
            self.assertEqual(self.request(path)[0], 200)
        self.assertNotIn("source_dir", self.get("/api/index"))
        clip = {"ranges": [{"id": "r", "in": 0.5, "out": 3.25}],
                "marks": [{"id": "m", "t": 1.25, "kind": "字", "text": "朝の光"},
                          {"id": "a", "t": 2.5, "kind": "コメント", "by": "claude"}]}
        draft = dict(self.empty, clips={self.name: clip}, custom={"key": [1, 2]})
        self.assertEqual(self.request("/api/plan", draft)[0], 200)
        first = self.get("/api/plan")
        self.assertEqual(first["clips"], draft["clips"])
        self.assertEqual(first["custom"], draft["custom"])
        self.assertEqual(self.request("/api/plan", dict(first, note="v2"))[0], 200)
        self.assertEqual(self.get("/api/history"), {"revisions": [1, 0]})
        self.assertEqual(self.request("/api/restore", {"target": 1, "rev": 2})[0], 200)
        restored = self.get("/api/plan")
        self.assertEqual(restored, dict(first, rev=3, saved_at=restored["saved_at"]))
        self.assertEqual(self.request("/api/restore", {"target": 0, "rev": 2})[0], 409)
        self.assertEqual(self.get("/api/rev"), {"rev": 3})

    def test_concurrent_post(self):
        barrier = Barrier(2)
        def write(label):
            barrier.wait(timeout=5)
            status, payload = self.request("/api/plan", dict(self.empty, note=label))
            return status, label, json.loads(payload)
        with ThreadPoolExecutor(2) as pool:
            winner, loser = sorted(pool.map(write, ["human", "agent"]))
        self.assertEqual((winner[0], loser[0]), (200, 409))
        self.assertEqual(loser[2], {"error": "stale", "rev": 1})
        self.assertEqual(self.get("/api/plan")["note"], winner[1])

    def test_missing_plan_returns_503(self):
        self.assertEqual(self.request("/api/plan", self.empty)[0], 200)
        self.server.store.path.rename(self.root / "aside")
        for body in (None, self.empty):
            status, raw = self.request("/api/plan", body)
            self.assertEqual((status, json.loads(raw)["error"]), (503, "missing_plan"))
        self.assertFalse(self.server.store.path.exists())

    def test_reject_unsafe_writes(self):
        for headers in ({"Origin": "https://example.invalid"}, {"Host": "example.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.request("/api/plan", self.empty, **headers)[0], 403)
        self.assertEqual(self.request("/api/plan", self.empty, **{"Content-Type": "text/plain"})[0], 415)
        for data in ([], dict(self.empty, source_dir="other"), dict(self.empty, rev=False)):
            self.assertEqual(self.request("/api/plan", data)[0], 400)
        self.assertFalse(self.server.store.path.exists())

    def test_invalid_times_and_empty_subtitles_keep_last_revision(self):
        self.assertEqual(self.request("/api/plan", self.empty)[0], 200)
        original = self.get("/api/plan")
        for clip in ({"ranges": [{"in": 1, "out": 4.001}]},
                     {"marks": [{"kind": "字", "t": 5, "text": "late"}]},
                     {"marks": [{"kind": "字", "t": 1, "text": " "}]}):
            bad = dict(original, clips={self.name: clip})
            self.assertEqual(self.request("/api/plan", bad)[0], 400)
            self.assertEqual(self.get("/api/plan"), original)

    def test_media_scope_and_seek(self):
        url = "/media/proxy/Sample%2001.mp4.mp4"
        path = self.root / "proxy" / "Sample 01.mp4.mp4"
        path.parent.mkdir()
        path.write_bytes(b"0123456789")
        self.assertEqual(self.request(url, Range="bytes=1-3"), (206, b"123"))
        self.assertEqual(self.request(url, Range="bytes=-2"), (206, b"89"))
        self.assertEqual(self.request(url, Range="bytes=10-")[0], 416)
        for invalid in ("/media/index.json", "/media/proxy/%2e%2e/index.json", "/plan.json"):
            self.assertEqual(self.request(invalid)[0], 404)
        path.unlink()
        path.symlink_to(self.root / "index.json")
        self.assertEqual(self.request(url)[0], 404)

    def test_no_silent_resolution_fallback(self):
        self.assertEqual(set(self.get("/api/index")["limits"]), {"540", "1080"})
        draft = dict(self.empty, clips={self.name: {"ranges": [{"in": 0, "out": 2}]}})
        self.assertEqual(self.request("/api/plan", draft)[0], 200)
        for route in ("/api/export", "/api/preview"):
            for key, value in (("height", 720), ("height", "1080"), ("height", True), ("resolution", 1080)):
                status, raw = self.request(route, {"rev": 1, key: value})
                self.assertEqual(status, 422)
                self.assertIn("解像度", json.loads(raw)["message"])
        self.assertFalse((self.root / "exports").exists())

    def test_output_checks_revision_and_review_before_render(self):
        clip = {"ranges": [{"in": 0, "out": 2}],
                "marks": [{"t": 1, "kind": "字", "text": "test", "by": "ai"}]}
        self.assertEqual(self.request("/api/plan", dict(self.empty, clips={self.name: clip}))[0], 200)
        self.assertEqual(self.request("/api/export", {"rev": 0})[0], 409)
        status, raw = self.request("/api/export", {"rev": 1})
        self.assertEqual(status, 422)
        self.assertIn("確認待ち", json.loads(raw)["message"])
        self.assertEqual(json.loads(raw)["english"],
                         f"{self.name}: Review all pending captions before exporting.")
        self.assertFalse((self.root / "exports").exists())
