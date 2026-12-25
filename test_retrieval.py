"""Run with python -m unittest. All responses are simulated."""

import json, tempfile, unittest
from pathlib import Path
from retrieval import collect, Quota, digest, read_queries
from common import rows, save


class Retrieval(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        self.src = root / "q.jsonl"
        self.out = root / "collection"
        save(self.src, [{"id": str(i), "query": f"query {i}"} for i in range(8)])
        self.calls = []
        self.cap = 100
        self.quota = Quota(["fake-first", "fake-second"], self.transport)

    def transport(self, key, q):
        if q is None:
            return {
                "key": {"limit": 1 if key == "fake-first" else None, "usage": 0},
                "account": {"plan_limit": self.cap, "plan_usage": 0},
            }
        self.calls.append((key, q))
        return {
            "results": [
                dict(raw_content="one"),
                dict(raw_content="two"),
                dict(raw_content="one"),
                dict(content="no raw"),
            ]
        }

    def launch(self, code=None, limit=100):
        collect(self.src, self.out, code, limit, self.quota)

    def token(self):
        return digest(
            [
                json.loads((self.out / "manifest.json").read_text()),
                rows(self.out / "pilot.jsonl"),
            ]
        )[:12]

    def test_review_switch_resume(self):
        self.launch()
        self.launch()
        self.assertEqual(len(self.calls), 5)
        self.assertEqual([k for k, q in self.calls[:2]], ["fake-first", "fake-second"])
        self.assertFalse((self.out / "tasks.jsonl").exists())
        with self.assertRaises(ValueError):
            self.launch("wrong")
        self.launch(self.token(), 1)
        self.launch()
        self.launch()
        self.assertEqual(len(self.calls), 8)
        tasks = rows(self.out / "tasks.jsonl")
        self.assertEqual(len(tasks), 8)
        self.assertEqual(len(tasks[0]["docs"]), 2)
        self.assertEqual(len(tasks[0]["meta"]["links"]), 4)
        self.assertFalse(
            any(b"fake-" in p.read_bytes() for p in self.out.rglob("*") if p.is_file())
        )

    def test_shared_stop(self):
        self.cap = 1
        with self.assertRaises(SystemExit):
            self.launch()
        self.assertEqual(len(self.calls), 1)

    def test_bad_quota(self):
        with self.assertRaises(ValueError):
            Quota(["dummy"], lambda *_: {}).select()

    def test_tamper(self):
        self.launch()
        code = self.token()
        (self.out / "pilot.jsonl").write_text("")
        with self.assertRaises(ValueError):
            self.launch(code)
        self.assertEqual(len(self.calls), 5)

    def test_pending(self):
        def interrupted(k, q):
            if q:
                raise TimeoutError
            return self.transport(k, q)

        self.quota.transport = interrupted
        with self.assertRaises(TimeoutError):
            self.launch()
        with self.assertRaises(SystemExit):
            self.launch()

    def test_answer_rejected(self):
        self.src.write_text(json.dumps(dict(id="q", query="what", answer="leak")))
        with self.assertRaises(ValueError):
            read_queries(self.src)
