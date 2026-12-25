"""Aggregate-only audit of frozen search calls. No HTTP or extraction to disk."""

from __future__ import annotations
import hashlib, json
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile
from common import Row, require
from prepare import norm


def records(z: ZipFile, table: str):
    paths = [
        p
        for p in z.namelist()
        if p.split("/")[-1] == table + ".jsonl" and "__MACOSX" not in p
    ]
    require(len(paths) == 1, "Expected one " + table + ".jsonl")
    with z.open(paths[0]) as f:
        for line in f:
            if line.strip():
                yield json.loads(line.decode("utf-8-sig"))


def fingerprint(text: str) -> bytes | None:
    s = norm(text or "")
    return hashlib.sha256(s.encode()).digest() if s else None


def call_id(r: Row) -> tuple:
    return tuple(
        r[k]
        for k in ("root_query_id", "call_order", "original_call_id", "branch", "stage")
    )


def overlaps(sets: list[set], stats: Counter) -> None:
    sets = [s for s in sets if s]
    if len(sets) < 2:
        return
    n = sum(map(len, sets))
    extra = n - len(set.union(*sets))
    stats["calls_with_data"] += 1
    stats["calls_with_overlap"] += int(extra > 0)
    stats["query_item_pairs"] += n
    stats["duplicate_pairs"] += extra


def audit(path: Path, exclude: Path | None = None) -> Row:
    excluded = {}
    known_bodies = set()
    if exclude:
        with ZipFile(exclude) as z:
            for table, key, body in [
                ("benchmark_dev_inputs", "question", "context"),
                ("benchmark_holdout_inputs", "question", "context"),
                ("training_business_10k", "query", "page_text"),
            ]:
                qs = set()
                for r in records(z, table):
                    qs.add(norm(r[key]))
                    known_bodies.add(fingerprint(r[body]))
                excluded[table] = qs
    known_bodies.discard(None)
    with ZipFile(path) as z:
        roots = {
            r["root_query_id"]: norm(r["root_query"] or "") for r in records(z, "roots")
        }
        calls = Counter(call_id(r) for r in records(z, "search_calls"))
        texts = {
            r["text_id"]: fingerprint(r["text"]) for r in records(z, "document_texts")
        }
        groups = defaultdict(lambda: defaultdict(lambda: [set(), set()]))
        lookup = {}
        stats = Counter()
        hit = defaultdict(set)
        for r in records(z, "searches"):
            stats["search_rows"] += 1
            uid = r["query_id"]
            key = call_id(r)
            q = norm(r["query"] or "")
            require(uid not in lookup, "duplicate query_id")
            lookup[uid] = None
            if not q or not roots.get(key[0]) or calls[key] != 1:
                stats["invalid_or_unmatched_searches"] += 1
                continue
            for table, qs in excluded.items():
                if q in qs:
                    hit[table].add(key[0])
            if r["status"] != "retrieved":
                stats["not_retrieved"] += 1
                continue
            lookup[uid] = (key, q)
            groups[key][q]
        body_hits = set()
        for r in records(z, "documents"):
            stats["doc_rows"] += 1
            pair = lookup.get(r["query_id"])
            if not pair:
                stats["unmatched_docs"] += 1
                continue
            key, q = pair
            urls, bodies = groups[key][q]
            url = (r.get("url") or "").strip()
            if url:
                urls.add(url)
            h = texts.get(r.get("page_text_id"))
            if h:
                bodies.add(h)
            else:
                stats["missing_body"] += 1
            if h in known_bodies:
                body_hits.add(key[0])
    per_stage = {}
    for stage in sorted({str(c[-1]) for c in calls}):
        subset = {k: g for k, g in groups.items() if str(k[-1]) == stage}
        u, b = Counter(), Counter()
        multi = set()
        for k, g in subset.items():
            overlaps([x[0] for x in g.values()], u)
            sets = [x[1] for x in g.values()]
            overlaps(sets, b)
            if sum(bool(s) for s in sets) >= 2 and len(set.union(*sets)) >= 2:
                multi.add(k[0])
        per_stage[stage] = dict(
            calls=sum(v for c, v in calls.items() if str(c[-1]) == stage),
            distinct_retrieved_queries_per_call=dict(
                Counter(len(g) for g in subset.values())
            ),
            roots_with_multi_query_multi_body_call=len(multi),
            exact_url=dict(u),
            normalized_body=dict(b),
        )
    report = dict(
        roots=len(roots),
        unique_nonempty_root_texts=len(set(roots.values()) - {""}),
        counts=dict(stats),
        by_stage=per_stage,
    )
    if exclude:
        report["overlap_root_counts"] = {
            t: dict(
                root_text=sum(bool(v) and v in qs for v in roots.values()),
                search_text=len(hit[t]),
            )
            for t, qs in excluded.items()
        }
        report["roots_with_known_body"] = len(body_hits)
    return report
