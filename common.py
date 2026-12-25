"""Offline JSONL and interval utilities. Offsets always count Unicode code points."""

from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Any, Iterable
from collections import defaultdict

Row = dict[str, Any]
Span = tuple[str, int, int]
Ranges = tuple[Span, ...]


def require(ok: object, message: str) -> None:
    if not ok:
        raise ValueError(message)


def rows(path: Path) -> list[Row]:
    out = []
    with path.open(encoding="utf-8-sig") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError as e:
                raise ValueError(f"{path} line {n}: invalid JSON") from e
            require(isinstance(item, dict), f"{path} line {n}: expected object")
            out.append(item)
    return out


def save(path: Path, data: Iterable[Row]) -> None:
    with path.open("x", encoding="utf-8") as f:
        for item in data:
            f.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + "\n")


def merge(spans: Iterable[Span]) -> Ranges:
    """Merge only adjacent or overlapping intervals within the same document."""
    out: list[Span] = []
    for d, a, b in sorted(spans):
        if out and out[-1][0] == d and a <= out[-1][2]:
            out[-1] = (d, out[-1][1], max(out[-1][2], b))
        else:
            out.append((d, a, b))
    return tuple(out)


def parse_spans(value: Any, docs: dict[str, str]) -> Ranges:
    require(isinstance(value, list), "expected span list")
    spans = []
    for s in value:
        require(isinstance(s, dict), "span must be an object")
        d, a, b = s.get("doc"), s.get("start"), s.get("end")
        require(isinstance(d, str) and d in docs, "unknown document")
        require(
            type(a) is int and type(b) is int and 0 <= a < b <= len(docs[d]),
            f"invalid span in {d}",
        )
        spans.append((d, a, b))
    return merge(spans)


def covers(have: Ranges, need: Ranges) -> bool:
    return bool(need) and all(
        any(d == e and x <= a and b <= y for e, x, y in have) for d, a, b in need
    )


def serialize(spans: Ranges) -> list[Row]:
    return [dict(doc=d, start=a, end=b) for d, a, b in spans]


def identifier(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def indexed(data: list[Row]) -> dict[str, Row]:
    require(all(identifier(x.get("id")) for x in data), "missing id")
    result = {x["id"]: x for x in data}
    require(len(result) == len(data), "duplicate id")
    return result


def validate(x: Row) -> None:
    """Validate a reviewed task. Draft rows are never scored."""
    require(
        identifier(x.get("root_id")) and identifier(x.get("question")),
        "root_id/question",
    )
    require(isinstance(x.get("state"), str), "state must be text")
    require(isinstance(x.get("docs"), list) and len(x["docs"]) >= 2, "need >=2 docs")
    docs = {k: v["text"] for k, v in indexed(x["docs"]).items()}
    require(all(identifier(t) for t in docs.values()), "empty document")
    gold = x["gold"]
    require(gold["status"] == "reviewed", "export reviewed rows only")
    require(isinstance(gold["facts"], list), "facts must be list")
    facts = indexed(gold["facts"])
    require(any(f["kind"] == "key" for f in facts.values()), "no key fact")
    for fact in facts.values():
        require(
            fact["kind"] in ("key", "auxiliary", "bridge")
            and identifier(fact["claim"]),
            "fact",
        )
        require(isinstance(fact["groups"], list), "groups must be list")
        for group in fact["groups"]:
            require(parse_spans(group, docs), "empty group: use [] for absent fact")
            require(
                all(docs[s["doc"]][s["start"] : s["end"]].strip() for s in group),
                "blank span",
            )
