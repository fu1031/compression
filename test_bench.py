"""Offline regression tests with fabricated evidence."""

import json, tempfile, unittest, hashlib
from pathlib import Path
from provider import Client, Missing, body_for, MODELS
from label import PLAN, convert, annotate
from prepare import task
from bench import run


class Tests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.pool = Path(td.name)
        self.x = task(
            dict(
                query="问题",
                result=dict(
                    search_agent_runs=[
                        dict(
                            presearch_queries=["甲", "乙"],
                            presearch_webs=[dict(content="证据"), dict(content="其他")],
                        )
                    ]
                ),
            )
        )
        self.fact = dict(
            kind="key", claim="事实", groups=[[dict(doc="d1", quote="证据")]]
        )
        self.a = dict(answer="答案", facts=[self.fact], risk="")
        self.plan = dict(needs=["条件"], risk="")

    def test_wrong_count(self):
        with self.assertRaisesRegex(ValueError, "needs=2, key=1"):
            convert(self.x, self.a, 2, [])

    def test_order(self):
        flags = []
        convert(
            self.x,
            dict(self.a, facts=[dict(self.fact, kind="auxiliary"), self.fact]),
            1,
            flags,
        )
        self.assertTrue(flags)

    def test_pipeline(self):
        stream = iter(
            [self.plan, self.a, self.plan, self.a, {"pass": True, "issues": []}]
        )
        self.assertEqual(
            annotate(self.x, lambda *args: next(stream), MODELS)["meta"]["queue"],
            "candidate",
        )

    def test_offline(self):
        with self.assertRaises(Missing):
            Client(self.pool, 0).ask("a", "A", PLAN, {})
        self.assertFalse(list(self.pool.iterdir()))

    def test_charged(self):
        old = self.pool / "openrouter_old"
        old.mkdir()
        (old / "usage.jsonl").write_text(
            json.dumps(dict(task="a", model=MODELS["A"], step="plan"))
        )
        with self.assertRaises(SystemExit):
            Client(self.pool, 2).ask("a", "A", PLAN, {})

    def test_cache(self):
        cache = self.pool / "openrouter_old" / "cache"
        cache.mkdir(parents=True)
        key = hashlib.sha256(body_for("A", PLAN, {})).hexdigest()
        (cache / (key + ".json")).write_text(json.dumps(self.plan))
        self.assertEqual(Client(self.pool, 0).ask("a", "A", PLAN, {}), self.plan)

    def test_empty(self):
        with self.assertRaisesRegex(ValueError, "needs=2, key=0, facts=0"):
            convert(self.x, dict(self.a, facts=[]), 2, [])

    def test_unknown_kinds(self):
        facts = [
            dict(self.fact, kind=name)
            for name in ("bridge", "auxiliary", "private-value", None)
        ]
        with self.assertRaisesRegex(
            ValueError, "auxiliary=1, bridge=1, unknown=1, missing=1"
        ) as exc:
            convert(self.x, dict(self.a, facts=facts), 2, [])
        self.assertNotIn("private-value", str(exc.exception))

    def test_case(self):
        flags = []
        convert(self.x, dict(self.a, facts=[dict(self.fact, kind=" KEY ")]), 1, flags)
        self.assertIn("normalized_kind", flags)

    def test_inspection_before_rejection(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from label import LABEL
        from unittest.mock import patch

        x = self.x
        cache = self.pool / "openrouter_old" / "cache"
        cache.mkdir(parents=True)
        (self.pool / "tasks.jsonl").write_text(json.dumps(x))
        q = dict(question=x["question"], state=x["state"])
        plan = dict(needs=["N1", "N2"], risk="")
        a = dict(
            facts=[
                dict(self.fact, kind="new_role", claim="private_claim"),
                dict(self.fact, kind="other_role", groups=[]),
            ],
            risk="private_risk",
        )
        for ins, pay, obj in [
            (PLAN, q, plan),
            (LABEL, dict(**q, needs=plan["needs"], docs=x["docs"]), a),
        ]:
            key = hashlib.sha256(body_for("A", ins, pay)).hexdigest()
            (cache / (key + ".json")).write_text(json.dumps(obj))
        for details in [False, True]:
            out = StringIO()
            with redirect_stdout(out), patch(
                "provider.request.build_opener", side_effect=AssertionError()
            ):
                run(self.pool, 0, 1, x["id"], details)
            self.assertIn("unknown=2", out.getvalue())
            for field in (
                "new_role",
                "other_role",
                "private_claim",
                "private_risk",
                '"unique": 1',
                '"groups": 0',
            ):
                self.assertEqual(field in out.getvalue(), details)
        self.assertFalse((self.pool / "annotations").exists())

    def test_details_never_online(self):
        with self.assertRaises(ValueError):
            run(self.pool, 1, 1, self.x["id"], True)
