import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import ingest


class TestIngest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / '素材 1'
        self.source.mkdir()
        self.work = self.root / 'work'

    def test_preview_collision_and_cached_run(self):
        for name, color in [('a.mov', 'red'), ('a.mp4', 'blue')]:
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            f'color=c={color}:s=320x180:r=30:d=1', '-an',
                            '-c:v', 'libx264', str(self.source / name)], check=True)

        def sources():
            return {p.name: hashlib.sha256(p.read_bytes()).digest()
                    for p in self.source.iterdir()}

        before = sources()
        ingest.main(self.source, self.work)
        index = json.loads((self.work / 'index.json').read_text())
        clips = index['clips']
        self.assertEqual([c['name'] for c in clips], ['a.mov', 'a.mp4'])
        for kind in ('proxy', 'poster'):
            paths = [self.work / c[kind] for c in clips]
            self.assertNotEqual(paths[0], paths[1])
            self.assertNotEqual(paths[0].read_bytes(), paths[1].read_bytes())
        for c in clips:
            meta = ingest.probe(self.work / c['proxy'])
            self.assertEqual((meta['h'], meta['fps']), (540, 30))
            self.assertAlmostEqual(meta['dur'], 1.0, delta=0.04)

        def times():
            return [(self.work / c[k]).stat().st_mtime_ns
                    for c in clips for k in ('proxy', 'poster')]
        stamps = times()
        ingest.main(self.source, self.work)
        self.assertEqual(stamps, times())
        for clip in clips:
            clip.pop("proxy_version")
        (self.work / "index.json").write_text(json.dumps(index))
        old_proxy = self.work / clips[0]["proxy"]
        old_proxy.write_bytes(b"old cache")
        ingest.main(self.source, self.work)
        self.assertNotEqual(old_proxy.read_bytes(), b"old cache")
        self.assertEqual(before, sources())

    def test_direct_and_linked_source_protected(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.source, target_is_directory=True)
        for path in (self.source, self.source / 'work', alias / 'work'):
            with self.assertRaises(SystemExit):
                ingest.main(self.source, path)
        self.assertEqual(list(self.source.iterdir()), [])

    def test_output_cannot_link_back_into_source(self):
        self.work.mkdir()
        (self.work / 'poster').symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(SystemExit):
            ingest.main(self.source, self.work)
        self.assertEqual(list(self.source.iterdir()), [])

    def test_no_mixing_projects(self):
        ingest.main(self.source, self.work)
        other = self.root / 'other'
        other.mkdir()
        before = (self.work / 'index.json').read_bytes()
        with self.assertRaises(SystemExit):
            ingest.main(other, self.work)
        self.assertEqual(before, (self.work / 'index.json').read_bytes())

    def test_natural_sort(self):
        self.assertEqual(sorted(['10.mov', '2.mov'], key=ingest.natural),
                         ['2.mov', '10.mov'])
