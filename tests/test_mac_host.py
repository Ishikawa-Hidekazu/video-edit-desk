"""Drive the same private pipe as the Mac window without opening an application."""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKER = [sys.executable, "-I", "-B", ROOT / "mac" / "host.py"]


def inventory(folder):
    return {p.relative_to(folder): (p.stat().st_mtime_ns, sha256(p.read_bytes()).digest())
            for p in folder.rglob("*") if p.is_file()}


def api(port, path, body=None, status=200):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        if body is None:
            conn.request("GET", "/api/" + path)
        else:
            conn.request("POST", "/api/" + path, json.dumps(body),
                         {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != status:
            raise AssertionError((path, response.status))
        return json.loads(response.read())
    finally:
        conn.close()


class MacHost(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.library = self.root / "Test Library"
        self.source = self.root / "第1回" / "素材"
        self.source.mkdir(parents=True)

    @contextmanager
    def worker(self):
        with subprocess.Popen([*WORKER, self.library],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as child:
            def command(**message):
                if message:
                    child.stdin.write(json.dumps(message).encode() + b"\n")
                while True:
                    self.assertTrue(select.select([child.stdout], [], [], 20)[0], "worker timeout")
                    response = json.loads(child.stdout.readline())
                    if "progress" not in response:
                        return response
            try:
                yield command
            finally:
                child.stdin.close()
                try:
                    self.assertEqual(child.wait(10), 0)
                except subprocess.TimeoutExpired:
                    child.kill()
                    raise

    def test_two_projects_reopen_and_disconnect(self):
        for name, color in [("A.mov", "red"), ("A.mp4", "blue"), ("C.m4v", "green")]:
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi",
                            "-i", f"color=c={color}:s=320x180:r=30:d=1", "-an",
                            "-c:v", "libx264", self.source / name], check=True)
        original = inventory(self.source)
        with self.worker() as run:
            self.assertEqual(run()["projects"], [])
            choice = run(action="inspect", source=str(self.source))["choice"]
            self.assertEqual(choice["matches"], [])
            self.assertGreater(choice["available"], 0)
            self.assertEqual(choice["count"], 3)
            opened = run(action="new", source=str(self.source))
            self.assertEqual(opened["project"]["name"], "第1回 / 素材")
            first = opened["project"]["id"]
            port = opened["port"]
            self.assertEqual(len(api(port, "index")["clips"]), 3)
            edit = api(port, "plan")
            edit["clips"]["A.mov"] = {"ranges": [{"id": "x", "in": 0, "out": 1}]}
            self.assertEqual(api(port, "plan", edit)["rev"], 1)
            api(port, "plan", edit, 409)
            saved = api(port, "plan")
        with self.assertRaises(OSError):
            api(port, "rev")
        work = self.library / first
        before = inventory(work)
        with self.worker() as run:
            self.assertEqual(run()["projects"][0]["rev"], 1)
            session = run(action="open", id=first)
            self.assertEqual(api(session["port"], "plan"), saved)
            unplugged = self.source.rename(self.root / "offline")
            result = api(session["port"], "export", {"rev": 1}, 422)
            self.assertEqual(result["error"], "unsupported")
            self.assertEqual(len(run(action="close")["projects"]), 1)
            self.assertIn("再接続", run(action="open", id=first)["error"])
            unplugged.rename(self.source)
            repeated = run(action="new", source=str(self.source))["choice"]["matches"]
            self.assertEqual([(p["id"], p["rev"]) for p in repeated], [(first, 1)])
            self.assertEqual([p for p in self.library.iterdir() if p.is_dir()], [work])
            other = self.root / "第2回" / "素材"
            other.mkdir(parents=True)
            for clip in self.source.iterdir():
                (other / clip.name).write_bytes(clip.read_bytes())
            second = run(action="new", source=str(other))
            self.assertEqual(second["project"]["name"], "第2回 / 素材")
            self.assertNotEqual(first, second["project"]["id"])
            second_edit = api(second["port"], "plan")
            self.assertEqual(second_edit["rev"], 0)
            second_edit["clips"]["C.m4v"] = {"ranges": [{"id": "y", "in": 0, "out": 0.5}]}
            self.assertEqual(api(second["port"], "plan", second_edit)["rev"], 1)
            both = run(action="close")["projects"]
            self.assertEqual(len(both), 2)
            self.assertEqual({(row["name"], row["rev"], row["count"]) for row in both},
                             {("第1回 / 素材", 1, 3), ("第2回 / 素材", 1, 3)})
            self.assertEqual(before, inventory(work))
            reopened = run(action="open", id=first)
            self.assertEqual(api(reopened["port"], "plan"), saved)
            run(action="close")
            extra = run(action="separate", source=str(self.source))
            self.assertNotEqual(extra["project"]["id"], first)
            self.assertEqual(extra["project"]["rev"], 0)
            self.assertEqual(len(run(action="close")["projects"]), 3)
            self.assertEqual(len(run(action="inspect", source=str(self.source))["choice"]["matches"]), 2)
            # Simulate a user replacing a clip in the second source only.
            (other / "A.mov").write_bytes(b"different")
            self.assertIn("変更", run(action="open", id=second["project"]["id"])["error"])
        self.assertEqual(original, inventory(self.source))
        self.assertEqual(before, inventory(work))

    def test_invalid_projects_and_partial_import(self):
        with self.worker() as run:
            self.assertEqual(run()["projects"], [])
            with self.worker() as duplicate:
                self.assertIn("起動中", duplicate()["error"])
            self.assertIn("error", run(action="open", id="../other"))
            for source in [self.root, self.library, self.source]:
                self.assertIn("error", run(action="new", source=str(source)))
            bad = self.source / "broken.mov"
            bad.write_bytes(b"not media")
            self.assertEqual(run(action="new", source=str(self.source))["projects"], [])
            (self.source / "link.mp4").symlink_to(bad)
            self.assertIn("リンク", run(action="new", source=str(self.source))["error"])
        self.assertEqual([p.name for p in self.library.iterdir()], [".lock"])

    def test_demo_is_separate_and_survives_restart(self):
        with self.worker() as run:
            self.assertEqual(run()["projects"], [])
            first = run(action="demo")
            self.assertEqual(first["project"]["id"], "demo")
            plan = api(first["port"], "plan")
            plan["clips"]["B.mp4"]["marks"][0]["text"] = "Keep this"
            self.assertEqual(api(first["port"], "plan", plan)["rev"], 2)
            self.assertEqual(run(action="close")["projects"], [])
        before = inventory(self.library / "Demo")
        with self.worker() as run:
            self.assertEqual(run()["projects"], [])
            second = run(action="demo")
            self.assertEqual(second["project"]["rev"], 2)
            self.assertEqual(api(second["port"], "plan")["clips"]["B.mp4"]["marks"][0]["text"], "Keep this")
        self.assertEqual(before, inventory(self.library / "Demo"))

    def test_never_replace_incomplete_demo(self):
        self.library.mkdir()
        demo = self.library / "Demo"
        demo.mkdir()
        (demo / "keep").write_bytes(b"keep")
        with self.worker() as run:
            run()
            self.assertIn("error", run(action="demo"))
        self.assertEqual((demo / "keep").read_bytes(), b"keep")
