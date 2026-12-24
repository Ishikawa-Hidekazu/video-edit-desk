"""Compare late cuts with decoding from zero; no real media."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import render
from sequence import Cut, Cue


def fixture(path, rate="30", *, options=()):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
                    f"testsrc2=size=160x90:rate={rate}:duration=24", *options,
                    "-threads", "1", "-c:v", "libx264", "-preset", "veryfast", "-sc_threshold", "0",
                    "-g", "48" if rate == "24" else "60", str(path)], check=True, timeout=12)
    return path


def compare(root, paths, cuts, offsets, height=540):
    reference = root / "reference"
    reference.mkdir()
    with patch("render.seekable_sources", return_value=set()):
        expected = render.render(reference, paths, cuts, offsets, render.DEFAULT_STYLE, height)
    with patch("render.run", wraps=render.run) as calls:
        actual = render.render(root, paths, cuts, offsets, render.DEFAULT_STYLE, height)
    seeks = sum(c.args[0].count("-ss") for c in calls.call_args_list)
    return expected, actual, seeks


class SeekTests(unittest.TestCase):
    def test_same_average_with_irregular_interior_pts(self):
        info = {"streams": [{"codec_type": "video", "codec_name": "h264", "start_pts": 0,
                            "nb_frames": "5", "duration_ts": 500, "time_base": "1/3000"}],
                "format": {"start_time": "0"},
                "packets": [{"pts": t, "duration": 100, "flags": "K_" if t in (0, 300) else "__"}
                            for t in (0, 200, 100, 300, 400)]}
        self.assertTrue(render.regular_video(info))
        info["packets"][1]["pts"] += 1
        self.assertFalse(render.regular_video(info))

    def test_scan_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            paths = {name: root / name for name in ("a.mp4", "b.mp4")}
            for path in paths.values():
                path.write_bytes(b"test")
            cuts = [Cut(name, 600, 601, i, ()) for i, name in enumerate(("a.mp4", "b.mp4") * 2)]
            with patch("render.SCAN_BUDGET", 7), patch("render.can_seek", return_value=True) as scan:
                self.assertEqual(render.seekable_sources(paths, cuts, {}), {"a.mp4"})
                self.assertEqual(scan.call_count, 1)

    def test_keyframes_reverse_contiguous_and_last(self):
        for rate in ("24", "30000/1001", "30"):
            with self.subTest(rate=rate), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = fixture(root / "a.mp4", rate)
                end = 721 if rate == "30000/1001" else 720
                cuts = []
                pos = 0
                for start, length in ((0, 1), (539, 1), (540, 1), (541, 4), (631, 2),
                                      (450, 3), (509, 1), (end - 1, 1)):
                    cuts.append(Cut(source.name, start, start + length, pos,
                                    (Cue(pos, pos + 1, "境界"),) if length > 1 else ()))
                    pos += length
                before, after, seeks = compare(root, {source.name: source}, cuts, {})
                self.assertEqual(seeks, 7)
                self.assertEqual(before.read_bytes(), after.read_bytes())

    def test_unsafe_inputs_stay_sequential(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vfr = fixture(root / "vfr.mp4", options=("-vf", "select=not(eq(n\\,125))", "-fps_mode", "vfr"))
            shifted = fixture(root / "later.mp4", options=("-output_ts_offset", "0.4"))
            for path in (vfr, shifted):
                cuts = [Cut(path.name, n, n + 1, i, ()) for i, n in enumerate((611, 570))]
                case = root / path.stem
                case.mkdir()
                before, after, seeks = compare(case, {path.name: path}, cuts, {})
                self.assertEqual(seeks, 0)
                self.assertEqual(before.read_bytes(), after.read_bytes())

    def test_mixed_tracks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            silent = fixture(root / "a.mp4")
            track = fixture(root / "b.mp4", options=("-itsoffset", "0.125", "-f", "lavfi", "-i",
                            "anullsrc=r=44100:cl=mono:d=23", "-c:a", "aac"))
            paths = {p.name: p for p in (silent, track)}
            streams = render.probe(track, root)
            offsets = {track.name: float(streams[1]["start_time"]) - float(streams[0]["start_time"])}
            cuts = [Cut(p.name, 555+i, 556+i, i, (), mute=i == 3)
                    for i, p in enumerate((track, silent, silent, track, track))]
            before, after, seeks = compare(root, paths, cuts, offsets, 1080)
            self.assertEqual(seeks, 2)
            self.assertEqual(before.read_bytes(), after.read_bytes())
            self.assertEqual(render.probe(after, root)[1]["duration_ts"], 8000)

    def test_no_scan_for_early_or_single_use_and_cache_invalidation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            p = fixture(root / "video.mp4")
            paths = {p.name: p}
            cuts = [Cut(p.name, n, n + 1, i, ()) for i, n in enumerate((20, 530, 512))]
            with patch("render.run", wraps=render.run) as commands:
                self.assertFalse(render.seekable_sources(paths, cuts[:2], {}))
                self.assertFalse(commands.called)
                self.assertEqual(render.seekable_sources(paths, cuts, {}), {p.name})
                self.assertEqual(render.seekable_sources(paths, cuts, {}), {p.name})
                self.assertEqual(commands.call_count, 1)
                replacement = fixture(root / "other.mp4", options=("-output_ts_offset", "1"))
                replacement.replace(p)
                self.assertFalse(render.seekable_sources(paths, cuts, {}))
                self.assertEqual(commands.call_count, 2)
