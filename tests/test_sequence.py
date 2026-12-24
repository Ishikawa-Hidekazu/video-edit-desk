import unittest

from sequence import Cue, Unsupported, sequence


class SequenceTests(unittest.TestCase):
    def setUp(self):
        self.index = {"source_dir": "demo", "clips": [{"name": n, "dur": 5} for n in "ABC"]}
        self.a = {"ranges": [{"in": 3, "out": 4}, {"in": 0, "out": 1}],
                  "marks": [{"kind": "字", "text": "first", "t": 0.25}]}
        self.plan = {"version": 1, "rev": 1, "order": ["C", "B", "A"],
                     "clips": {"A": self.a, "B": {"skip": True, "ranges": [{"in": 1, "out": 2}]},
                               "C": {"ranges": [{"in": 1, "out": 1.5}]}}}

    def test_order_skip_boundaries(self):
        cuts = sequence(self.plan, self.index, final=True)
        self.assertEqual([(c.name, c.start, c.end, c.offset) for c in cuts],
                         [("C", 30, 45, 0), ("A", 90, 120, 15), ("A", 0, 30, 45)])
        self.assertEqual(cuts[-1].cues, (Cue(53, 75, "first"),))

    def test_pending_and_outside(self):
        mark = self.a["marks"][0]
        mark["by"] = "claude"
        self.assertEqual(len(sequence(self.plan, self.index, final=False)), 3)
        with self.assertRaisesRegex(Unsupported, "確認待ち"):
            sequence(self.plan, self.index, final=True)
        del mark["by"]
        mark["t"] = 1
        with self.assertRaisesRegex(Unsupported, "範囲外"):
            sequence(self.plan, self.index, final=True)

    def test_cue_truncation_and_repeat(self):
        self.a["ranges"] = [{"in": 0, "out": 5}] * 2
        self.a["marks"].append({"kind": "字", "text": "next", "t": 0})
        cuts = sequence(self.plan, self.index, final=True)
        self.assertEqual(cuts[1].cues, (Cue(15, 23, "next"), Cue(23, 83, "first")))
        self.assertEqual(cuts[2].cues[0].start, 165)

    def test_no_silent_drop(self):
        for key, value in (("hook", [{}]), ("music", [{}]), ("future", 1), ("order", ["A", "A"])):
            with self.assertRaises(Unsupported):
                sequence(dict(self.plan, **{key: value}), self.index, final=True)
        self.a["marks"][0]["kind"] = "注釈"
        with self.assertRaisesRegex(Unsupported, "注釈"):
            sequence(self.plan, self.index, final=True)

    def test_skip_does_not_bypass_review(self):
        self.a["skip"] = True
        self.a["marks"][0]["by"] = "ai"
        with self.assertRaisesRegex(Unsupported, "確認待ち"):
            sequence(self.plan, self.index, final=True)
        del self.a["marks"][0]["by"]
        cuts = sequence(self.plan, self.index, final=True)
        self.assertEqual([c.name for c in cuts], ["C"])
        self.a["skip"] = False
        self.plan["order"] = ["A"]
        cuts = sequence(self.plan, self.index, final=True)
        self.assertEqual([c.name for c in cuts], ["A", "A", "C"])
        self.assertEqual(cuts[1].cues[0].text, "first")
