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
