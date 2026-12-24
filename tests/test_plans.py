import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from plans import Conflict, MissingPlan, PlanStore


def writer(root, label, ready, results):
    store = PlanStore(root)
    plan = store.load()
    ready.wait(timeout=10)
    try:
        store.save(dict(plan, note=label))
        results.put(("saved", label))
    except Conflict as exc:
        results.put(("conflict", exc.rev))


class PlanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = PlanStore(temp.name)
        self.empty = self.store.load()

    def test_empty_read_only_and_roundtrip(self):
        self.assertEqual(self.empty, {"version": 1, "rev": 0, "clips": {}})
        self.assertFalse(self.store.path.exists())
        clip = {"skip": False, "ranges": [{"id": "r", "in": 0, "out": 2, "crop": {"p": 85}}],
                "marks": [{"kind": "字", "text": "朝", "t": 1, "extra": True, "by": "claude"}]}
        draft = dict(self.empty, clips={"demo.mp4": clip}, future={"list": [False, None]})
        first = self.store.save(draft)
        self.assertEqual(draft["rev"], 0)
        self.assertEqual(first["rev"], 1)
        edited = self.store.load()
        edited["clips"]["demo.mp4"]["marks"][0]["text"] = "夜"
        self.store.save(edited)
        self.assertEqual(self.store.load(), dict(edited, rev=2, saved_at=self.store.load()["saved_at"]))
        self.assertEqual(self.store.load()["future"], draft["future"])
        self.assertEqual(self.store.revisions(), [1, 0])
        restored = self.store.restore(1, 2)
        self.assertEqual(restored["clips"], first["clips"])
        self.assertEqual(restored["rev"], 3)
        with self.assertRaises(Conflict):
            self.store.restore(0, 2)
        self.assertEqual(self.store.restore(2, 3)["clips"], edited["clips"])
        self.assertEqual(self.store.restore(0, 4)["clips"], {})

    def test_two_processes_one_winner(self):
        ctx = multiprocessing.get_context("spawn")
        ready, results = ctx.Barrier(2), ctx.Queue()
        workers = [ctx.Process(target=writer, args=(self.store.root, label, ready, results))
                   for label in ("human", "agent")]
        for p in workers:
            p.start()
        for p in workers:
            p.join(timeout=15)
            self.assertEqual(p.exitcode, 0)
        self.assertCountEqual([results.get(timeout=2) for _ in workers],
                              [("saved", self.store.load()["note"]), ("conflict", 1)])
        self.assertEqual(self.store.load()["rev"], 1)

    def test_invalid_plan_and_corrupt_disk_never_reset(self):
        first = self.store.save(self.empty)
        before = self.store.path.read_bytes()
        for bad in ({"version": 2}, {"rev": True}, {"unknown": float("nan")},
                    {"clips": {"a": {"ranges": [{"in": 1, "out": 1}]}}}):
            with self.assertRaises(ValueError):
                self.store.save(dict(first, **bad))
            self.assertEqual(self.store.path.read_bytes(), before)
        for data in (b"{", b'{"version":1,"rev":1,"rev":1,"clips":{}}'):
            self.store.path.write_bytes(data)
            with self.assertRaises(ValueError):
                self.store.save(first)
            self.assertEqual(self.store.path.read_bytes(), data)

    def test_backup_and_replace_fail_closed_then_retry(self):
        first = self.store.save(self.empty)
        before = self.store.path.read_bytes()
        replace = os.replace
        for fail_path in (self.store.history / "1.json", self.store.path):
            def fail(src, dest):
                if dest == fail_path:
                    raise OSError("Injected failure")
                replace(src, dest)
            with patch("plans.os.replace", side_effect=fail), self.assertRaises(OSError):
                self.store.save(dict(first, note="not saved"))
            self.assertEqual(self.store.path.read_bytes(), before)
            self.assertFalse(list(self.store.root.rglob("tmp*")))
        self.assertEqual(self.store.save(first)["rev"], 2)

    def test_revision_zero_history_alone_blocks_reinitialization(self):
        first = self.store.save(dict(self.empty, note="original"))
        self.assertEqual(self.store.revisions(), [0])
        away = self.store.root / "away"
        self.store.path.rename(away)
        for action in (self.store.load, lambda: self.store.save(self.empty),
                       lambda: self.store.save(first), lambda: self.store.restore(0, 1)):
            with self.assertRaises(MissingPlan):
                action()
        self.assertFalse(self.store.path.exists())
        self.assertEqual(self.store.revisions(), [0])
        away.rename(self.store.path)
        self.assertEqual(self.store.load(), first)
        self.assertEqual(self.store.save(first)["rev"], 2)

    def test_initial_replace_error_can_retry(self):
        replace = os.replace
        def fail(src, dest):
            if dest == self.store.path:
                raise OSError("Injected failure")
            replace(src, dest)
        with patch("plans.os.replace", side_effect=fail), self.assertRaises(OSError):
            self.store.save(self.empty)
        self.assertEqual(self.store.revisions(), [])
        self.assertFalse(self.store.path.exists())
        self.assertEqual(self.store.save(self.empty)["rev"], 1)

    def test_bad_history_does_not_replace_plan(self):
        first = self.store.save(self.empty)
        (self.store.history / "0.json").write_bytes(b"{")
        with self.assertRaises(ValueError):
            self.store.restore(0, 1)
        self.assertEqual(self.store.load(), first)

    def test_reject_links(self):
        self.store.path.symlink_to(self.store.root / "missing")
        with self.assertRaises(OSError):
            self.store.save(self.empty)

    def test_reject_history_link(self):
        self.store.history.symlink_to(self.store.root)
        with self.assertRaises(OSError):
            self.store.save(self.empty)
