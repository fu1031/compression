import json, tempfile, unittest
from pathlib import Path
from zipfile import ZipFile
from agent_audit import audit


def bundle(path, **tables):
    with ZipFile(path, "w") as z:
        for k, rs in tables.items():
            z.writestr(
                "test/" + k + ".jsonl", "".join(json.dumps(r) + "\n" for r in rs)
            )


class AuditTest(unittest.TestCase):
    def test_grouping(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.zip", Path(d) / "b.zip"
            calls = [
                dict(
                    root_query_id=1,
                    call_order=i,
                    branch="a",
                    original_call_id=str(i),
                    stage="pre",
                )
                for i in [1, 2]
            ]
            bundle(
                a,
                roots=[dict(root_query_id=1, root_query="Root text")],
                search_calls=calls,
                searches=[
                    dict(calls[i == 3], query_id=i, query=q, status="retrieved")
                    for i, q in enumerate(["A", " a ", "B", "C"])
                ],
                documents=[
                    dict(query_id=i, url=url, page_text_id=t)
                    for i, url, t in [
                        (0, "u", 1),
                        (1, "u", 1),
                        (2, "u", 2),
                        (2, "v", 3),
                        (3, "v", 3),
                    ]
                ],
                document_texts=[
                    dict(text_id=i, text=s)
                    for i, s in [(1, "t"), (2, " T "), (3, "other")]
                ],
            )
            bundle(
                b,
                benchmark_dev_inputs=[],
                benchmark_holdout_inputs=[dict(question="root text", context="other")],
                training_business_10k=[dict(query="b", page_text="new")],
            )
            r = audit(a, b)
            p = r["by_stage"]["pre"]
            self.assertEqual(p["distinct_retrieved_queries_per_call"], {2: 1, 1: 1})
            for k in ["exact_url", "normalized_body"]:
                self.assertEqual(p[k]["duplicate_pairs"], 1)
                self.assertEqual(p[k]["query_item_pairs"], 3)
            self.assertEqual(r["roots_with_known_body"], 1)
            self.assertEqual(
                r["overlap_root_counts"]["training_business_10k"]["search_text"], 1
            )
            self.assertEqual(
                r["overlap_root_counts"]["benchmark_holdout_inputs"]["root_text"], 1
            )
            self.assertNotIn("root text", json.dumps(r))
