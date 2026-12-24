from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import desk


class DemoTests(unittest.TestCase):
    def test_check_does_not_create_or_serve(self):
        with patch("sys.argv", ["desk.py", "--demo", "--check"]), patch("desk.diagnose") as check, \
                patch("desk.demo_workspace") as create, patch("desk.make_server") as server, redirect_stdout(StringIO()):
            desk.main()
            check.assert_called_once()
            create.assert_not_called()
            server.assert_not_called()

    def test_work_and_demo_do_not_mix(self):
        with patch("sys.argv", ["desk.py", "--demo", "--work", "existing"]), \
                patch("desk.demo_workspace") as create, redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            desk.main()
        create.assert_not_called()

    def test_new_folders_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp, patch("desk.tempfile.gettempdir", return_value=tmp), \
                patch("sample.sample") as sample, redirect_stdout(StringIO()):
            sample.side_effect = subprocess.CalledProcessError(1, "ffmpeg")
            with self.assertRaisesRegex(desk.Unsupported, "--demo"):
                desk.demo_workspace()
            first = sample.call_args.args[0]
            sample.side_effect = lambda root: root / "workspace"
            second = desk.demo_workspace().parent
            self.assertNotEqual(first, second)
            for folder in (first, second):
                self.assertEqual(folder.parent, Path(tmp).resolve())
                self.assertTrue(folder.is_dir())

    def test_check_space_before_creating(self):
        with patch("desk.shutil.disk_usage") as usage, patch("desk.tempfile.mkdtemp") as create:
            usage.return_value.free = 1
            with self.assertRaisesRegex(desk.Unsupported, "1GiB"):
                desk.demo_workspace()
            create.assert_not_called()
