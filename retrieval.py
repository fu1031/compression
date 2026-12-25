"""Tavily retrieval only. No inference requests; freeze source text before labelling."""

from __future__ import annotations
import getpass, hashlib, json, os, random, re
from datetime import datetime, timezone
from pathlib import Path
from urllib import request, error
from common import Row, rows, require, save
from provider import NoRedirect, write

OPTIONS = dict(
    search_depth="basic",
    max_results=10,
    include_answer=False,
    include_raw_content="text",
    auto_parameters=False,
    include_usage=True,
)
PILOT = 5


def digest(v: object) -> str:
    return hashlib.sha256(
        json.dumps(v, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def api(key: str, query: str | None) -> Row:
    """Fixed HTTPS host, no redirects, never serialize request credentials."""
    req = request.Request(
        "https://api.tavily.com/" + ("usage" if query is None else "search"),
        data=None if query is None else json.dumps(dict(OPTIONS, query=query)).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    try:
        with request.build_opener(NoRedirect()).open(req, timeout=100) as res:
            obj = json.load(res)
    except error.HTTPError as e:
        raise SystemExit(
            f"Tavily HTTP {e.code}. Paused without retry or switching keys."
        ) from None
    except (OSError, ValueError):
        raise SystemExit(
            "Unconfirmed Tavily response. Check network and usage before resuming."
        ) from None
    require(isinstance(obj, dict), "Unexpected response")
    return obj


def number(v: object) -> int:
    require(
        type(v) in (int, float) and v >= 0 and int(v) == v, "Unrecognized quota; paused"
    )
    return int(v)


class Quota:
    """Only use operator-authorized keys for one plan. Stop at the shared ceiling."""

    def __init__(self, keys: list[str], transport=api):
        self.keys = list(dict.fromkeys(k.strip() for k in keys if k.strip()))
        self.transport = transport
        self.remaining = None
        self.index = 0
        self.allowance = {}

    def select(self) -> str:
        while self.index < len(self.keys):
            key = self.keys[self.index]
            status = self.transport(key, None)
            account = status.get("account") or {}
            current = number(account.get("plan_limit")) - number(
                account.get("plan_usage")
            )
            self.remaining = (
                current if self.remaining is None else min(current, self.remaining)
            )
            if self.remaining < 1:
                raise SystemExit("Shared plan exhausted. Paused.")
            info = status.get("key")
            require(
                isinstance(info, dict) and "limit" in info, "Unknown key quota; paused"
            )
            used = number(info.get("usage"))
            cap = info["limit"]
            left = self.remaining if cap is None else number(cap) - used
            left = min(left, self.allowance.get(self.index, left))
            if left < 1:
                self.index += 1
                print("Key cap reached. Checking next authorized key.")
                continue
            self.remaining -= 1
            self.allowance[self.index] = left - 1
            return key
        raise SystemExit("No authorized key with available quota. Paused.")


def read_queries(path: Path) -> list[Row]:
    data = rows(path)
    seen = set()
    for t in data:
        require(
            set(t) <= {"id", "query", "search_queries"},
            "Use public query inputs only, no answers, documents or traces",
        )
        uid = t.get("id")
        require(
            isinstance(uid, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", uid)
            and uid not in seen,
            "Invalid/duplicate id",
        )
        seen.add(uid)
        sq = t.get("search_queries", [])
        require(isinstance(sq, list) and len(sq) <= 4, "Expected up to four rewrites")
        q = [t.get("query")] + sq
        require(
            all(isinstance(s, str) and s.strip() and len(s) <= 400 for s in q),
            "Invalid query",
        )
        t["search_queries"] = list(dict.fromkeys(s.strip() for s in q))
    require(data, "No questions")
    random.Random(42).shuffle(data)
    return data


def snapshot(t: Row, results: list[Row]) -> Row:
    docs = []
    links = []
    bodies = {}
    for qi, res in enumerate(results):
        for rank, r in enumerate(res["results"], 1):
            body = r.get("raw_content")
            link = dict(
                query_id=qi, rank=rank, url=r.get("url"), score=r.get("score"), doc=None
            )
            links.append(link)
            if not isinstance(body, str) or not body.strip():
                continue
            if body not in bodies:
                bodies[body] = "d" + str(len(docs) + 1)
                docs.append(
                    dict(id=bodies[body], title=r.get("title") or "", text=body)
                )
            link["doc"] = bodies[body]
    return dict(
        id=t["id"],
        root_id=t["id"],
        question=t["query"],
        state="",
        docs=docs,
        meta=dict(
            queries=t["search_queries"],
            links=links,
            source="tavily",
            queue="ready" if len(docs) >= 2 else "insufficient_docs",
        ),
    )


def collect(
    src: Path, out: Path, approve: str | None, budget: int, quota: Quota | None = None
) -> None:
    data = read_queries(src)
    spec = dict(input_sha=digest(data), options=OPTIONS, pilot=PILOT)
    manifest = out / "manifest.json"
    if manifest.exists():
        require(
            json.loads(manifest.read_text(encoding="utf8")) == spec,
            "Input/settings changed. Choose a new folder.",
        )
    else:
        require(
            not out.exists() and not approve, "Start pilot with a new output folder"
        )
        write(manifest, spec)
    if (out / "tasks.jsonl").exists():
        print("Already completed", out)
        return
    pilot = out / "pilot.jsonl"
    approval = out / "approved.json"
    pilot_size = min(PILOT, len(data))
    token = None
    if pilot.exists():
        token = digest([spec, rows(pilot)])[:12]
        if approve:
            require(approve == token, "Wrong review code")
        if approval.exists():
            require(json.loads(approval.read_text())["code"] == token, "Pilot changed")
    else:
        require(not approve and not approval.exists(), "No completed pilot")
    ready = approval.exists()
    if approve and not ready:
        require(any(len(t["docs"]) >= 2 for t in rows(pilot)), "No usable pilot data")
    done = []
    calls = 0
    for i, t in enumerate(data):
        if i == pilot_size and not ready:
            break
        hits = []
        for q in t["search_queries"]:
            f = out / "cache" / (digest([OPTIONS, q]) + ".json")
            if not f.exists():
                require(
                    not (i < pilot_size and token),
                    "Missing reviewed snapshot. No re-fetch.",
                )
                pending = f.with_suffix(".pending")
                if pending.exists():
                    raise SystemExit(
                        f"Unconfirmed request: {pending}. Check usage before clearing marker."
                    )
                if calls >= budget:
                    print("Request cap reached. Repeat to continue.")
                    return
                if quota is None:
                    raw = (
                        os.getenv("TAVILY_API_KEYS")
                        or os.getenv("TAVILY_API_KEY")
                        or getpass.getpass("Tavily key(s), comma separated (hidden): ")
                    )
                    quota = Quota(raw.split(","))
                key = quota.select()
                f.parent.mkdir(exist_ok=True)
                pending.touch(exist_ok=False)
                res = quota.transport(key, q)
                calls += 1
                require(
                    isinstance(res.get("results"), list), "Missing results; check usage"
                )
                write(
                    f,
                    dict(
                        query=q,
                        results=res["results"],
                        request_id=res.get("request_id"),
                        usage=res.get("usage"),
                        utc=datetime.now(timezone.utc).isoformat(),
                    ),
                )
                pending.unlink()
                credits = (res.get("usage") or {}).get("credits")
                if credits is not None and credits != 1:
                    raise SystemExit("Unexpected charge. Paused.")
            hits.append(json.loads(f.read_text(encoding="utf8")))
        done.append(snapshot(t, hits))
        if len(done) == pilot_size:
            fingerprint = digest([spec, done])[:12]
            require(not token or token == fingerprint, "Pilot does not match cache")
            if not token:
                atomic_rows(pilot, done)
            if approve:
                write(approval, dict(code=fingerprint))
                ready = True
            if not ready:
                for item in done:
                    print(
                        item["id"],
                        "docs",
                        len(item["docs"]),
                        "hits",
                        len(item["meta"]["links"]),
                    )
                preview = out / "pilot_review.txt"
                with preview.open("w", encoding="utf-8-sig") as report:
                    for row in done:
                        print(row["id"], row["question"], file=report)
                        for link in row["meta"]["links"]:
                            print(
                                link["rank"],
                                link["doc"] or "NO BODY",
                                link["url"],
                                file=report,
                            )
                        for doc in row["docs"]:
                            print(
                                doc["id"],
                                doc["title"],
                                len(doc["text"]),
                                doc["text"][:350],
                                file=report,
                            )
                        print(file=report)
                print("Review", preview, "then append --approve", fingerprint)
                return
    good = [t for t in done if len(t["docs"]) >= 2]
    atomic_rows(out / "excluded.jsonl", [t for t in done if len(t["docs"]) < 2])
    atomic_rows(out / "tasks.jsonl", good)
    print("Ready", len(good), "excluded", len(done) - len(good), "new searches", calls)


def atomic_rows(path: Path, items: list[Row]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    save(tmp, items)
    tmp.replace(path)
