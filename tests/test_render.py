from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import desk
from plans import Conflict, PlanStore
from render import check_limits, movie, probe, run, style_for
from sample import sample
from sequence import Cut, Unsupported


def pixels(file):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(file), "-an",
                                    "-vf", "scale=240:135", "-pix_fmt", "rgb24",
                                    "-f", "rawvideo", "-"])


class RenderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = PlanStore(sample(self.root))
        self.index = desk.read_index(self.store.root)

    def test_proof(self):
        def originals():
            return {p.name: p.read_bytes() for p in (self.root / "source").iterdir()}
        before = originals()
        with self.assertRaisesRegex(Unsupported, "確認待ち"), movie(self.store, self.index, 1, final=True):
            self.fail()
        self.assertFalse((self.store.root / "exports").exists())
        with movie(self.store, self.index, 1, final=False) as preview:
            frames = pixels(preview)
        self.assertFalse(preview.exists())
        plan = self.store.load()
        for clip in plan["clips"].values():
            for mark in clip["marks"]:
                del mark["by"]
        self.store.save(plan)
        with self.assertRaises(Conflict), movie(self.store, self.index, 1, final=True):
            self.fail()
        with movie(self.store, self.index, 2, final=True) as out:
            original = out.read_bytes()
            streams = probe(out, self.root)
            self.assertEqual(len(streams), 1)
            self.assertEqual(float(streams[0]["duration"]), 3)
            self.assertEqual(pixels(out), frames)
        size = 240 * 135 * 3
        self.assertEqual(len(frames), size * 90)
        for n in range(90):
            frame = frames[n*size:(n+1)*size]
            self.assertGreater(frame[2 if n < 45 else 0], 210, n)
            white = sum(min(rgb) > 150 for rgb in zip(frame[::3], frame[1::3], frame[2::3]))
            self.assertEqual(white > 5, 15 <= n < 45 or n >= 60, n)
        with self.assertRaisesRegex(Unsupported, "上書き"), movie(self.store, self.index, 2, final=True):
            self.fail()
        self.assertEqual(out.read_bytes(), original)
        self.assertEqual(originals(), before)

    def test_hd_and_default_share_framing_but_not_files(self):
        (self.store.root / "proxy").rename(self.store.root / "unused")
        plan = self.store.load()
        for clip in plan["clips"].values():
            for mark in clip["marks"]:
                del mark["by"]
        self.store.save(plan)
        with movie(self.store, self.index, 2, final=True) as sd:
            self.assertEqual(sd.name, "rev-2.mp4")
            baseline = sd.read_bytes()
            small = pixels(sd)
        with movie(self.store, self.index, 2, final=False, height=1080) as preview:
            expected = pixels(preview)
        with movie(self.store, self.index, 2, final=True, height=1080) as hd:
            self.assertEqual(hd.name, "rev-2-1080p.mp4")
            stream, = probe(hd, self.root)
            self.assertEqual((stream["width"], stream["height"], stream["avg_frame_rate"],
                              stream["nb_frames"]), (1920, 1080, "30/1", "90"))
            self.assertEqual(expected, pixels(hd))
            saved = hd.read_bytes()
        with self.assertRaisesRegex(Unsupported, "上書き"), movie(
                self.store, self.index, 2, final=True, height=1080):
            self.fail()
        self.assertEqual(hd.read_bytes(), saved)
        self.assertEqual(sd.read_bytes(), baseline)

        def bounds(frame):
            points = [divmod(i, 240) for i, rgb in enumerate(zip(frame[::3], frame[1::3], frame[2::3]))
                      if min(rgb) > 150]
            return [v for axis in zip(*points) for v in (min(axis), max(axis))]

        size = 240 * 135 * 3
        for n in (0, 14, 15, 44, 45, 59, 60, 89):
            sl = slice(n * size, (n + 1) * size)
            self.assertGreater(expected[sl][2 if n < 45 else 0], 210)
            for a, b in zip(bounds(small[sl]), bounds(expected[sl]), strict=True):
                self.assertAlmostEqual(a, b, delta=2)

    def test_portrait_padding_and_rejected_wrong_size(self):
        source = self.root / "source" / "portrait.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
                        "color=c=red:s=180x320:r=30:d=0.2", "-an", "-c:v", "libx264",
                        str(source)], check=True)
        st = source.stat()
        self.index["clips"].append({"name": source.name, "dur": 0.2,
                                    "key": f"{st.st_size}:{st.st_mtime_ns}"})
        plan = self.store.load()
        plan["clips"] = {source.name: {"ranges": [{"in": 0, "out": 0.2}]}}
        self.store.save(plan)
        for height in (540, 1080):
            with movie(self.store, self.index, 2, final=False, height=height) as path:
                red = pixels(path)[:240*3:3]
                visible = [x for x, level in enumerate(red) if level > 128]
                self.assertAlmostEqual(min(visible), 82, delta=1)
                self.assertAlmostEqual(max(visible), 157, delta=1)

        def wrong_size(path, cwd):
            streams = probe(path, cwd)
            if path.name == "render.mp4":
                streams[0]["height"] = 540
            return streams

        with patch("render.probe", wrong_size), self.assertRaisesRegex(Unsupported, "解像度"):
            with movie(self.store, self.index, 2, final=True, height=1080):
                self.fail()
        self.assertFalse((self.store.root / "exports").exists())
        self.assertFalse(list(self.store.root.rglob("render.mp4")))

    def test_preflight_boundaries(self):
        for height in (540, 1080):
            cut = Cut("clip", 0, 1, 0, ())
            for frames in (17999, 18000):
                check_limits(height, [cut] * 63 + [Cut("clip", 0, frames - 63, 63, ())])
            with self.assertRaisesRegex(Unsupported, "1範囲超過"):
                check_limits(height, [cut] * 65)
            with self.assertRaisesRegex(Unsupported, "1コマ超過"):
                check_limits(height, [Cut("clip", 0, 18001, 0, ())])

    def test_single_output_low_space_and_deadline(self):
        original = set(self.root.rglob("*"))
        with patch("render.shutil.disk_usage", return_value=SimpleNamespace(free=100)):
            with self.assertRaisesRegex(Unsupported, "容量"), movie(self.store, self.index, 1, final=False):
                self.fail()
        with patch("render.time.monotonic", side_effect=[0, 181]):
            with self.assertRaisesRegex(Unsupported, "時間"), movie(self.store, self.index, 1, final=False):
                self.fail()
        self.assertEqual(set(self.root.rglob("*")), original)
        with movie(self.store, self.index, 1, final=False) as path:
            self.assertTrue(path.is_file())

    def test_one_frame_blue_then_red(self):
        plan = self.store.load()
        plan["clips"] = {"B.mp4": {"ranges": [{"in": 0, "out": 1 / 30}]},
                         "A.mp4": {"ranges": [{"in": 0.5, "out": 1}]}}
        self.store.save(plan)
        with movie(self.store, self.index, 2, final=True) as out:
            frames = pixels(out)
            size = 240 * 135 * 3
            self.assertEqual(len(frames), 16 * size)
            self.assertGreater(frames[2], 210)
            for n in range(1, 16):
                self.assertGreater(frames[size*n], 210)

    def batch_plan(self, count):
        plan = self.store.load()
        plan["clips"] = {}
        for name, start in (("B.mp4", 0), ("A.mp4", 4), ("C.mp4", 8)):
            n = min(count - start, 4)
            if n > 0:
                plan["clips"][name] = {
                    "ranges": [{"in": i / 10, "out": i / 10 + 1/30} for i in range(n)],
                    "marks": [{"t": i / 10, "kind": "字", "text": "境界"}
                              for i in range(n) if i + start in (3, 4, 7)]}
        plan["order"] = ["B.mp4", "A.mp4", "C.mp4"]
        return self.store.save(plan)["rev"]

    def test_batch_edges(self):
        size = 240 * 135 * 3
        for count in (3, 4, 5, 8, 9):
            rev = self.batch_plan(count)
            height = 1080 if count in (5, 9) else 540
            with patch("render.run", wraps=run) as commands:
                with movie(self.store, self.index, rev, final=True, height=height) as path:
                    frames = pixels(path)
            args = [call.args[0] for call in commands.call_args_list]
            self.assertLessEqual(max(cmd.count("-i") for cmd in args), 4)
            self.assertEqual(sum("copy" in cmd for cmd in args), int(count > 4))
            self.assertEqual(len(frames), size * count)
            for i in range(count):
                frame = frames[i*size:(i+1)*size]
                self.assertEqual(max(range(3), key=lambda k: frame[k]), (2, 0, 1)[i // 4])
                white = sum(min(rgb) > 150 for rgb in zip(frame[::3], frame[1::3], frame[2::3]))
                self.assertEqual(white > 5, i in (3, 4, 7), (count, i))
            if count == 9:
                with movie(self.store, self.index, rev, final=False, height=height) as preview:
                    self.assertEqual(pixels(preview), frames)

    def test_batch_failure_preserves_existing_files(self):
        rev = self.batch_plan(5)
        root = self.store.root
        with movie(self.store, self.index, rev, final=True) as existing:
            before = existing.read_bytes()
        initial = set(root.rglob("*"))

        def fail_second(args, cwd, **kwargs):
            if "-filter_complex" in args and cwd.name == "4":
                self.assertTrue((cwd.parent / "0" / "part.mov").exists())
                raise Unsupported("途中停止")
            return run(args, cwd, **kwargs)

        with patch("render.run", fail_second), self.assertRaisesRegex(Unsupported, "途中停止"):
            with movie(self.store, self.index, rev, final=True, height=1080):
                self.fail()
        self.assertEqual(set(root.rglob("*")), initial)
        for step in (0, 1, 2):
            space = [SimpleNamespace(free=2**32)] * step + [SimpleNamespace(free=1)]
            with patch("render.shutil.disk_usage", side_effect=space):
                with self.assertRaisesRegex(Unsupported, "容量"), movie(
                        self.store, self.index, rev, final=True, height=1080):
                    self.fail()
            self.assertEqual(set(root.rglob("*")), initial)

        def partial_copy(args, cwd, **kwargs):
            if "copy" in args:
                Path(args[-1]).write_bytes(b"partial")
                raise Unsupported("連結失敗")
            return run(args, cwd, **kwargs)

        with patch("render.run", partial_copy), self.assertRaisesRegex(Unsupported, "連結失敗"):
            with movie(self.store, self.index, rev, final=True, height=1080):
                self.fail()
        self.assertEqual(set(root.rglob("*")), initial)
        with movie(self.store, self.index, rev, final=True, height=1080) as ready:
            self.assertEqual(probe(ready, root)[0]["nb_frames"], "5")
        self.assertEqual(existing.read_bytes(), before)

    def test_style_is_external_and_matches_preview(self):
        settings = self.root / "subtitles.json"
        settings.write_text('{"size":28,"bottom":128}')
        style = style_for(settings)
        self.assertEqual(style_for(), {"size": 32, "bottom": 48})
        with movie(self.store, self.index, 1, final=False, style=style) as file:
            preview = pixels(file)
        plan = self.store.load()
        for clip in plan["clips"].values():
            for mark in clip["marks"]:
                del mark["by"]
        self.store.save(plan)
        with movie(self.store, self.index, 2, final=True, style=style) as file:
            self.assertEqual(preview, pixels(file))
        def bottom(frames):
            frame = frames[20*240*135*3:21*240*135*3]
            return max(i // 240 for i, rgb in enumerate(zip(frame[::3], frame[1::3], frame[2::3]))
                       if min(rgb) > 150)
        with movie(self.store, self.index, 2, final=False) as file:
            self.assertAlmostEqual(bottom(pixels(file)) - bottom(preview), 20, delta=2)
        for bad in ('{"size":100}', '{"extra":true}', '{"bottom":true}'):
            settings.write_text(bad)
            with self.assertRaises(Unsupported):
                style_for(settings)

    def test_protect_paths(self):
        (self.store.root / "exports").symlink_to(self.root / "source")
        plan = self.store.load()
        for clip in plan["clips"].values():
            for mark in clip["marks"]:
                del mark["by"]
        self.store.save(plan)
        with self.assertRaisesRegex(Unsupported, "リンク"), movie(self.store, self.index, 2, final=True):
            self.fail()
        self.index["clips"][0]["key"] = "stale"
        with self.assertRaisesRegex(Unsupported, "変わって"), movie(self.store, self.index, 2, final=False):
            self.fail()
