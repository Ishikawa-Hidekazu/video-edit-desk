from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
from threading import Event
from unittest.mock import patch

import desk
import render
from sequence import Unsupported
from test_previews import PreviewFixture


class CancelTests(PreviewFixture):
    def post(self, path, body):
        status, _, raw = self.request("/api/" + path, body)
        self.assertEqual(status, 200, raw)
        return json.loads(raw)

    def prepare(self, operation="export"):
        return self.post("render/prepare", {"operation": operation})["job"]

    def cancel(self, job):
        return self.post("render/cancel", {"job": job})["status"]

    def snapshot(self):
        return {path: path.read_bytes() if path.is_file() else None for path in self.root.rglob("*")}

    def test_preparation_and_isolation(self):
        job = self.prepare()
        with desk.make_server(self.work) as other:
            with self.assertRaises(Unsupported):
                other.jobs.find(job)
        for header in ({"Origin": "https://example.invalid"}, {"Host": "example.invalid"},
                       {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.request("/api/render/cancel", {"job": job}, **header)[0], 403)
        self.assertEqual(self.request("/api/preview/open", {"job": job, "rev": 1})[0], 422)
        self.assertEqual(self.server.jobs.find(job).state, "prepared")
        self.assertEqual(self.post("render/progress", {"job": job})["stage"], "waiting")
        self.assertEqual(self.request("/api/render/progress", {"job": job}, Origin="https://example.invalid")[0], 403)
        with patch("desk.movie") as movie:
            self.assertEqual(self.cancel(job), "cancelled")
            self.assertEqual(self.cancel(job), "cancelled")
            self.assertEqual(self.post("export", {"rev": 1, "job": job}), {"status": "cancelled"})
            movie.assert_not_called()
        self.server.jobs.find(job).expires = 0
        self.assertEqual(self.request("/api/render/cancel", {"job": job})[0], 422)
        self.prepare()
        self.assertNotIn(job, self.server.jobs.items)

    def test_mid_batch_reap_and_retry(self):
        url = self.open()["url"]
        old = self.request(url)[2]
        self.post("export", {"rev": 1})
        store = self.server.store
        plan = store.load()
        plan["clips"] = {"B.mp4": {"ranges": [{"in": i/10, "out": (i+1)/10} for i in range(5)]}}
        rev = store.save(plan)["rev"]
        marker = self.work / "unknown"
        marker.mkdir()
        (marker / "render.mp4").write_bytes(b"unrelated")
        before = self.snapshot()
        started = Event()
        children = []
        spawn = subprocess.Popen
        run = render.run

        def capture(args, **kwargs):
            child = spawn(args, **kwargs)
            if args[0] == sys.executable:
                children.append(child)
                started.set()
            return child

        def pause_second(args, cwd, **kwargs):
            if cwd.name == "4" and "-filter_complex" in args:
                self.assertTrue((cwd.parent / "0/part.mov").is_file())
                return run([sys.executable, "-B", "-c", "import time; time.sleep(12)"], cwd, timeout=6)
            return run(args, cwd, **kwargs)

        job, other = self.prepare(), self.prepare()
        with patch("render.run", pause_second), patch("jobs.subprocess.Popen", capture), ThreadPoolExecutor(1) as worker:
            future = worker.submit(self.post, "export", {"job": job, "rev": rev})
            self.assertTrue(started.wait(5))
            status = self.post("render/progress", {"job": job})
            self.assertEqual(status, {"status": "running", "stage": "encode", "completed": 12, "total": 15})
            self.assertEqual(self.cancel(other), "cancelled")
            self.assertEqual(self.server.jobs.find(job).state, "running")
            self.assertEqual(self.cancel(job), "stopping")
            self.assertIn(self.cancel(job), ("stopping", "cancelled"))
            self.assertEqual(future.result(timeout=3), {"status": "cancelled"})
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].returncode)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.request(url)[2], old)
        self.assertEqual(self.cancel(job), "cancelled")
        self.assertEqual(self.post("render/progress", {"job": job})["status"], "cancelled")
        output = self.post("export", {"job": self.prepare(), "rev": rev})
        self.assertTrue((self.work / output["file"]).is_file())

    def test_just_before_commit_and_retry(self):
        for operation, module in (("preview/open", desk), ("export", render)):
            with self.subTest(operation=operation):
                hit, proceed = Event(), Event()
                commit = module.committing

                def paused(state):
                    hit.set()
                    self.assertTrue(proceed.wait(5))
                    return commit(state)

                job = self.prepare(operation)
                before = self.snapshot()
                with patch.object(module, "committing", paused), ThreadPoolExecutor(1) as worker:
                    future = worker.submit(self.post, operation, {"job": job, "rev": 1})
                    try:
                        self.assertTrue(hit.wait(5))
                        self.assertEqual(self.cancel(job), "stopping")
                    finally:
                        proceed.set()
                    self.assertEqual(future.result(), {"status": "cancelled"})
                self.assertEqual(before, self.snapshot())
                self.assertFalse(self.pool.items)
                retry = self.prepare(operation)
                result = self.post(operation, {"job": retry, "rev": 1})
                if operation == "preview/open":
                    self.assertEqual(self.cancel(retry), "ready")
                    self.assertEqual(self.request(result["url"])[0], 200)
                    self.pool.release(result["url"])
                else:
                    self.assertTrue((self.work / result["file"]).is_file())

    def test_saved_before_reply_wins(self):
        hit, proceed = Event(), Event()
        reply = desk.Handler.reply

        def delay(handler, data, *args):
            if "file" in data:
                hit.set()
                self.assertTrue(proceed.wait(5))
            return reply(handler, data, *args)

        job = self.prepare()
        with patch.object(desk.Handler, "reply", delay), ThreadPoolExecutor(1) as worker:
            future = worker.submit(self.post, "export", {"job": job, "rev": 1})
            try:
                self.assertTrue(hit.wait(5))
                before = self.snapshot()
                self.assertEqual(self.cancel(job), "saved")
            finally:
                proceed.set()
            self.assertEqual(future.result(), {"file": "exports/rev-1.mp4"})
        self.assertEqual(self.cancel(job), "saved")
        self.assertEqual(self.request("/api/export", {"job": job, "rev": 1})[0], 422)
        self.assertEqual(self.snapshot(), before)
