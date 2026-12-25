"""Build draft pools from recorded presearch only. No external access."""

from __future__ import annotations

from collections import Counter
import gzip
import hashlib
import json

from pathlib import Path
import random
import unicodedata
from typing import Iterator
from common import Row, identifier, require, save


def unpack(value: object) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def extract(x: Row) -> Row:
    """Never combine later search results, answers or system prompts with the presearch pool."""
    r = x.get("result") or x
    runs = r.get("search_agent_runs") or []
    u = runs[0] if runs else {}
    q = x.get("query") or r.get("raw_query") or u.get("raw_query")
    require(identifier(q), "no_question")
    raw = unpack(u.get("presearch_webs"))
    source = "presearch_webs"
    if isinstance(raw, dict):
        raw = raw.get("quotes")
    if not raw:
        obj = unpack(u.get("presearch_quotes_json"))
        if isinstance(obj, dict):
            raw = list(obj.values())
            source = "presearch_quotes_json"
    if not raw:
        # Only use explicit system_presearch messages. Later tool replies are not valid here.
        values = [
            unpack(m.get("content"))
            for m in u.get("search_messages", [])
            if m.get("role") == "tool"
        ]
        pools = [
            v["quotes"]
            for v in values
            if isinstance(v, dict)
            and v.get("result_source") == "system_presearch"
            and v.get("quotes")
        ]
        require(len(pools) == 1, "no_unique_presearch")
        raw, source = pools[0], "system_presearch"
    require(isinstance(raw, list) and len(raw) >= 2, "not_multi_doc")
    docs = []
    for i, v in enumerate(raw, 1):
        require(isinstance(v, dict), "invalid_document")
        body = v.get("content") or v.get("snippet")
        require(identifier(body), "incomplete_body")
        title = v.get("title", "")
        docs.append(
            dict(id=f"d{i}", title=title if isinstance(title, str) else "", text=body)
        )
    usage = ((r.get("search_token_usage") or {}).get("presearch") or {}).get(
        "delivered"
    ) or {}
    count = usage.get("document_count")
    require(count is None or count == len(docs), "count_mismatch")
    rounds = sum(n for v in runs if type(n := v.get("search_rounds")) is int and n > 0)
    gate = (u.get("jev_gate") or {}).get("decision")
    meta = dict(
        pool=source,
        logged_rounds=rounds,
        gate=gate if gate in ("stop", "search") else "unknown",
        body_chars=sum(len(d["text"]) for d in docs),
    )
    return dict(
        question=q,
        state="",
        docs=docs,
        meta=meta,
        gold=dict(status="draft", answer="", facts=[]),
    )


def lines(path: Path) -> Iterator[tuple[int, object]]:
    op = gzip.open if path.suffix.lower() == ".gz" else open
    with op(path, "rt", encoding="utf-8-sig") as f:
        for i, s in enumerate(f, 1):
            if s.strip():
                yield i, unpack(s)


def norm(q: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", q).casefold().split())


def task(x: Row) -> Row:
    y = extract(x)
    u = (x.get("result") or x)["search_agent_runs"][0]
    queries = unpack(u.get("presearch_queries"))
    require(
        isinstance(queries, list) and all(map(identifier, queries)),
        "queries_missing_or_invalid",
    )
    require(len(set(map(norm, queries))) >= 2, "single_query")
    qmap = unpack(u.get("presearch_web_meta_map"))
    qmap = qmap if isinstance(qmap, dict) else {}
    raw = unpack(u.get("presearch_webs"))
    if isinstance(raw, dict):
        raw = raw.get("quotes")
    if y["meta"]["pool"] != "presearch_webs":
        raw = [{} for _ in y["docs"]]
    idx = [str(t.get("index", "")).strip("[] ") for t in raw]
    links = []
    for d, i in zip(y["docs"], idx):
        v = qmap.get(i) if i and idx.count(i) == 1 else None
        v = v if isinstance(v, dict) else {}
        j = v.get("query_id")
        if (
            type(j) is not int
            or not 0 <= j < len(queries)
            or queries[j] != v.get("search_query")
        ):
            j = None
        links.append(
            dict(
                doc=d["id"],
                query_id=j,
                match=v.get("match_method"),
                source=v.get("score_source"),
                candidate_rank=v.get("candidate_rank"),
                attribution="proxy" if j is not None else "unknown",
            )
        )
    y["meta"].update(queries=queries, links=links, search_bucket="unknown_per_record")
    y["id"] = y["root_id"] = hashlib.sha256(norm(y["question"]).encode()).hexdigest()[
        :24
    ]
    return y


def build(src: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=False)
    pool = {}
    issues = []
    n = 0
    for i, x in lines(src):
        n += 1
        try:
            require(isinstance(x, dict), "invalid_record")
            y = task(x)
            require(y["id"] not in pool, "duplicate_question")
            y["meta"]["line"] = i
            pool[y["id"]] = y
        except (TypeError, AttributeError, IndexError, KeyError, ValueError) as e:
            issues.append(
                dict(line=i, reason=str(e) if type(e) == ValueError else "schema")
            )
    items = list(pool.values())
    random.Random(42).shuffle(items)
    save(out / "tasks.jsonl", items)
    save(out / "issues.jsonl", issues)
    info = dict(
        records=n,
        eligible_unique=len(items),
        excluded=Counter(z["reason"] for z in issues),
        docs=sum(len(t["docs"]) for t in items),
        links=Counter(l["attribution"] for t in items for l in t["meta"]["links"]),
        query_counts=Counter(len(t["meta"]["queries"]) for t in items),
    )
    s = json.dumps(info, indent=2)
    (out / "inventory.json").write_text(s, encoding="utf8")
    print(s)
    require(items, "no eligible tasks, see inventory")
