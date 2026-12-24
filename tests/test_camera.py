"""Camera-like files generated from colors and silence. No external media."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import desk
import ingest
from plans import PlanStore
from render import movie, sources_for
from sequence import Cut, Unsupported
from tracks import select_tracks


def inspect(path):
    return json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-show_chapters",
         "-of", "json", str(path)], timeout=10))


def camera(root):
    raw = root / "clean.mp4"
    src = root / "source"
    src.mkdir()
    path = src / "rotated.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
                    "color=c=blue:s=320x180:r=30:d=1", "-f", "lavfi", "-i",
                    "anullsrc=r=48000:cl=mono:d=1", "-vf", "drawbox=w=160:h=180:color=red:t=fill",
                    "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(raw)], check=True, timeout=10)
    metadata = b";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=FixtureChapter\n"
    subprocess.run(["ffmpeg", "-v", "error", "-n", "-display_rotation:v:0", "90", "-i", str(raw),
                    "-f", "ffmetadata", "-i", "pipe:0", "-map", "0", "-c", "copy",
                    "-map_chapters", "1", "-timecode", "01:02:03:04", "-metadata", "title=FixtureTitle",
                    "-metadata", "location=+01.2345+006.7890/", "-metadata", "creation_time=2001-02-03T04:05:06Z",
                    "-metadata:s:v:0", "handler_name=FixtureVideo", "-metadata:s:a:0", "handler_name=FixtureAudio",
                    str(path)], input=metadata, check=True, timeout=10)
    return path


class CameraTests(unittest.TestCase):
    def test_track_policy(self):
        v, a, d = {"codec_type": "video"}, {"codec_type": "audio", "channels": 2}, {"codec_type": "data"}
        for count in (0, 1, 3, 4):
            self.assertEqual(select_tracks([d]*count + [v]), (v, None))
            self.assertEqual(select_tracks([a, d, v] + [d]*count), (v, a))
        for streams in ([v, v], [a, a, v], [dict(v, disposition={"attached_pic": 1})],
                        [v, dict(v, disposition={"timed_thumbnails": 1})], [v, dict(a, channels=6)],
                        [v, {}], [v, {"codec_type": "subtitle"}], [v, {"codec_type": "attachment"}], [d]):
            with self.subTest(streams=streams), self.assertRaises(Unsupported):
                select_tracks(streams)

    def assert_stripped(self, path, types):
        info = inspect(path)
        self.assertEqual([st["codec_type"] for st in info["streams"]], types)
        self.assertFalse(info["chapters"])
        for item in [info["format"], *info["streams"]]:
            tags = item.get("tags", {})
            self.assertNotIn("Fixture", str(tags))
            self.assertFalse({"title", "timecode", "creation_time", "location", "location-eng"} & tags.keys(), tags)
            self.assertFalse(any(s.get("rotation") for s in item.get("side_data_list", [])))
        return info["streams"][0]

    def test_rotation_and_source_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = camera(root)
            original = src.read_bytes()
            info = inspect(src)
            self.assertTrue(info["chapters"])
            self.assertIn("data", [st["codec_type"] for st in info["streams"]])
            for tag in ("location", "creation_time", "timecode", "FixtureVideo", "FixtureAudio", "FixtureTitle"):
                self.assertIn(tag, str(info))
            work = root / "work"
            ingest.main(src.parent, work)
            index = desk.read_index(work)
            clip, = index["clips"]
            self.assertEqual((clip["w"], clip["h"]), (180, 320))
            for key in ("proxy", "poster"):
                stream = self.assert_stripped(work / clip[key], ["video", "audio"] if key == "proxy" else ["video"])
                self.assertLess(stream["width"], stream["height"])
            store = PlanStore(work)
            for count in (1, 5):
                plan = store.load()
                plan["clips"] = {src.name: {"ranges": [{"in": 0, "out": .2} for _ in range(count)]}}
                rev = store.save(plan)["rev"]
                with movie(store, index, rev, final=(count == 5)) as output:
                    stream = self.assert_stripped(output, ["video", "audio"])
                    self.assertEqual(int(stream["nb_frames"]), count * 6)
                    frame = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", str(output),
                                                     "-frames:v", "1", "-vf", "scale=96:54", "-f", "rawvideo",
                                                     "-pix_fmt", "rgb24", "-"], timeout=10)
                    self.assertLess(max(frame[:3]), 20)
                    self.assertGreater(frame[(10*96+48)*3+2], 200)
                    self.assertGreater(frame[(44*96+48)*3], 200)
            self.assertEqual(src.read_bytes(), original)
            with patch("render.probe", return_value=[{"codec_type": "video"}, {"codec_type": "unknown"}]):
                with self.assertRaises(Unsupported):
                    sources_for(work.resolve(), index, [Cut(src.name, 0, 6, 0, ())])
