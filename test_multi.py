from unittest import TestCase
from multi import compile_paths, annotate
from unittest.mock import Mock


class TestMulti(TestCase):
    def setUp(self):
        self.t = dict(
            id="x",
            question="影片的导演出生在哪国？",
            docs=[
                dict(id=str(i), text=s)
                for i, s in enumerate(["导演甲", "甲生于乙国", "导演出生于乙国"])
            ],
        )
        self.p = dict(needs=[dict(id="n1", text="出生国", role="key")], risk="")
        self.a, self.b, self.c = [
            dict(doc=d["id"], quote=d["text"], fact=d["text"]) for d in self.t["docs"]
        ]

    def raw(self, paths):
        return dict(
            coverage=[dict(need_id="n1", claim="乙国" if paths else "", paths=paths)],
            risk="",
        )

    def check(self, x):
        return compile_paths(self.t, self.p, self.raw(x))["coverage"][0]

    def test_and(self):
        self.assertEqual(self.check([[self.a, self.b]])["min_docs"], 2)

    def test_or(self):
        self.assertEqual(self.check([[self.a, self.b], [self.c]])["min_docs"], 1)

    def test_zero(self):
        self.assertIsNone(self.check([])["min_docs"])

    def test_invalid(self):
        for x in [
            [[]],
            [[self.a], [self.a, self.b]],
            [[self.a, self.a]],
            [[dict(self.a, quote="错")]],
        ]:
            with self.assertRaises(ValueError):
                self.check(x)

    def test_pipeline(self):
        api = Mock()
        api.ask.side_effect = [
            self.p,
            self.raw([[self.a, self.b], [self.c]]),
            {"pass": True, "issues": []},
        ]
        r = {}
        annotate(self.t, api, r)
        self.assertEqual(r["status"], "verified_draft")
        self.assertNotIn("docs", api.ask.call_args_list[0].args[-1])

    def test_reject(self):
        api = Mock()
        api.ask.side_effect = [
            self.p,
            self.raw([[self.a]]),
            {"pass": False, "issues": ["不充分"]},
        ]
        with self.assertRaises(ValueError):
            annotate(self.t, api, {})

    def test_probes(self):
        import rubric

        ev = compile_paths(self.t, self.p, self.raw([[self.a, self.b], [self.c]]))
        self.assertEqual(rubric.probe(ev, self.t["docs"], "0:0:3"), [])
        self.assertEqual(rubric.probe(ev, self.t["docs"], "0:0:3,1:0:5"), ["n1"])
        self.assertEqual(rubric.probe(ev, self.t["docs"], "2:0:7"), ["n1"])
        with self.assertRaises(ValueError):
            rubric.probe(ev, self.t["docs"], "2:0:8")

    def test_occurrences(self):
        import rubric

        self.assertEqual(rubric.locate("abcdabc", "abc", 2), 4)
        for j in (None, 0, True, 3):
            with self.assertRaises(ValueError):
                rubric.locate("abcdabc", "abc", j)

    def test_judge(self):
        import rubric

        for val in ("uncertain", "fail", True):
            with self.assertRaises(ValueError):
                rubric.accept(
                    {
                        "scores": dict(dict.fromkeys(rubric.AXES, "pass"), binding=val),
                        "issues": [],
                    }
                )

    def test_frozen(self):
        import rubric

        api = Mock()
        api.ask.side_effect = [
            self.raw([[self.c]]),
            dict(scores=dict.fromkeys(rubric.AXES, "pass"), issues=[]),
        ]
        r = {}
        annotate(self.t, api, r, v2=True, frozen=self.p)
        self.assertEqual(r["status"], "verified_draft")
        self.assertEqual(api.ask.call_count, 2)
        self.assertEqual(
            r["evidence"]["evidence_units"]["2@0-7"]["context_span"], [0, 7]
        )

    def test_recovery_no_teacher_and_cached_result(self):
        from multi import recover
        import rubric, tempfile
        from pathlib import Path

        self.t["docs"][2]["text"] += "；" + self.c["quote"]
        saved = dict(
            question_id="x",
            question=self.t["question"],
            version="multi-v2",
            plan=self.p,
            error="ambiguous quote",
            raw=self.raw([[self.c]]),
        )
        api = Mock()
        api.ask.return_value = dict(
            scores=dict.fromkeys(rubric.AXES, "pass"), occurrences={"1": 2}, issues=[]
        )
        report = Mock()
        with tempfile.TemporaryDirectory() as d:

            def replay(send):
                recover(self.t, saved, Path(d), self.p, api, send, report)

            replay(False)
            api.ask.assert_not_called()
            replay(True)
            replay(True)
            api.ask.assert_called_once()
            self.assertEqual(api.ask.call_args.args[1], "B")
            self.assertNotIn("occurrence", self.c)
            self.assertIn("2@8-15", report.call_args.args[1]["evidence_units"])

    def test_invalid_resolution(self):
        import rubric

        raw = self.raw([[self.c]])
        self.t["docs"][2]["text"] *= 2
        options = rubric.locations(self.t, raw)
        for bad in [{}, {"1": None}, {"1": True}, {"1": 3}, {"1": 1, "2": 1}]:
            with self.assertRaises(ValueError):
                rubric.resolve(raw, options, bad)
