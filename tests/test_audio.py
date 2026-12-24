from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import desk
import ingest
from plans import PlanStore
from render import audio_filter, movie, probe
from sequence import Cut, Unsupported


class AudioTests(unittest.TestCase):
    def audio_workspace(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        source = root / "source"
        source.mkdir()
        for name in ("track.mp4", "none.mp4"):
            cmd = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
                   "color=c=red:s=320x180:r=24:d=2"]
            if name == "track.mp4":
                cmd += ["-itsoffset", "0.125", "-f", "lavfi", "-i",
                        "anullsrc=r=44100:cl=mono:d=1.75", "-c:a", "aac"]
            subprocess.run(cmd + ["-c:v", "libx264", str(source / name)], check=True)
        work = root / "work"
        ingest.main(source, work)
        return PlanStore(work), desk.read_index(work)

    def test_mixed_and_muted_segments(self):
        store, index = self.audio_workspace()
        plan = store.load()
        for order in (["track.mp4", "none.mp4"], ["none.mp4", "track.mp4"]):
            plan["order"] = order
            plan["clips"] = {"track.mp4": {"ranges": [{"in": 0, "out": 1/30},
                                                       {"in": 0.25, "out": 1.25},
                                                       {"in": 1.5, "out": 2, "mute": True}]},
                             "none.mp4": {"ranges": [{"in": 0, "out": 0.5}]}}
            plan = store.save(plan)
            height = 1080 if order[0] == "none.mp4" else 540
            with movie(store, index, plan["rev"], final=True, height=height) as path:
                video, audio = probe(path, store.root)
                self.assertEqual(video["height"], height)
                self.assertEqual(int(video["nb_frames"]), 61)
                self.assertEqual((audio["sample_rate"], audio["channels"]), ("48000", 2))
                self.assertAlmostEqual(float(video["start_time"]), float(audio["start_time"]), delta=0.001)
                self.assertAlmostEqual(float(audio["duration"]), 61/30, delta=0.002)

    def test_pcm_batches_and_single_aac_encode(self):
        store, index = self.audio_workspace()
        plan = store.load()
        for height, order in ((540, ["track.mp4", "none.mp4"]), (1080, ["none.mp4", "track.mp4"])):
            plan["order"] = order
            plan["clips"] = {
                name: {"ranges": [{"in": i / 10, "out": i / 10 + length / 30,
                                   "mute": name == "track.mp4" and i == 2}
                                  for i, length in enumerate(lengths)]}
                for name, lengths in zip(order, ((1, 2, 3, 1), (1, 3, 2, 2, 1)))
            }
            plan = store.save(plan)
            with movie(store, index, plan["rev"], final=True, height=height) as path:
                video, audio = probe(path, path.parent)
                self.assertEqual(video["nb_frames"], "16")
                self.assertEqual(audio["time_base"], "1/48000")
                self.assertEqual(audio["duration_ts"], 16 * 1600)
                self.assertEqual(float(audio["start_time"]), 0)

    def test_pcm_duration_guard(self):
        store, index = self.audio_workspace()
        plan = store.load()
        plan["clips"] = {"track.mp4": {"ranges": [{"in": 0, "out": 0.1}] * 5}}
        rev = store.save(plan)["rev"]

        def short_track(path, cwd):
            streams = probe(path, cwd)
            if path.name == "part.mov":
                self.assertEqual(streams[1]["duration_ts"], 12 * 1600)
                streams[1]["duration_ts"] -= 1
            return streams

        with patch("render.probe", short_track), self.assertRaisesRegex(Unsupported, "音声"):
            with movie(store, index, rev, final=True):
                self.fail()
        self.assertFalse((store.root / "exports").exists())
        self.assertFalse(list(store.root.rglob("part.mov")))

    def test_routing(self):
        cut = Cut("clip", 15, 45, 0, ())
        signal = audio_filter(2, cut, {"clip": 0.125})
        self.assertIn("[2:a:0]", signal)
        self.assertIn("0.125000000", signal)
        self.assertIn("start_sample=24000:end_sample=72000", signal)
        muted = Cut("clip", 15, 45, 0, (), mute=True)
        self.assertEqual(audio_filter(2, muted, {"clip": 0}), audio_filter(2, cut, {}))
        self.assertIn("anullsrc", audio_filter(2, muted, {"clip": 0}))
