"""Single CLI for presearch evidence annotation."""

import argparse, hashlib, json, os
from pathlib import Path
from collections import Counter
from common import rows
from label import annotate, VERSION, RULE, PLAN, LABEL, CHECK
from prepare import build
from provider import Client, MODELS, Missing, write

RELEASE = "2.4.0"
SCHEMA = "one-key-per-need-v1.1"


def inspect_reply(role: str, instruction: str, payload: dict, reply: dict) -> None:
    """Show local evidence for role adjudication before enforcing the label schema."""
    if instruction not in (PLAN, LABEL):
        return

    def emit(name: str, data: object) -> None:
        print(role, name, json.dumps(data, ensure_ascii=False))

    if instruction == PLAN:
        emit("needs", reply.get("needs"))
        emit("plan_risk", reply.get("risk"))
        return
    docs = {d["id"]: d["text"] for d in payload["docs"]}
    facts = reply.get("facts")
    if isinstance(facts, list):
        for i, f in enumerate(facts, 1):
            if not isinstance(f, dict):
                continue
            groups = f.get("groups")
            counts = Counter()
            if isinstance(groups, list):
                for group in groups:
                    if not isinstance(group, list) or not group:
                        counts["invalid_group"] += 1
                        continue
                    for item in group:
                        doc = item.get("doc") if isinstance(item, dict) else None
                        quote = item.get("quote") if isinstance(item, dict) else None
                        body = docs.get(doc) if isinstance(doc, str) else None
                        if not body or not isinstance(quote, str) or not quote.strip():
                            counts["invalid_span"] += 1
                            continue
                        pos = body.find(quote)
                        counts[
                            (
                                "missing"
                                if pos < 0
                                else (
                                    "ambiguous"
                                    if body.find(quote, pos + 1) >= 0
                                    else "unique"
                                )
                            )
                        ] += 1
            emit(
                "fact",
                dict(
                    index=i,
                    kind=f.get("kind"),
                    groups=len(groups) if isinstance(groups, list) else None,
                    spans=dict(counts),
                ),
            )
            emit("claim", f.get("claim"))
    emit("extract_risk", reply.get("risk"))


def run(
    pool: Path, limit: float, count: int, task_id: str | None, details: bool = False
) -> None:
    if details and (limit or not task_id):
        raise ValueError("details requires offline inspection of one task")
    src = pool / "tasks.jsonl"
    tasks = rows(src)
    client = Client(pool, limit)
    spec = dict(
        data=hashlib.sha256(src.read_bytes()).hexdigest(),
        schema=SCHEMA,
        prompt_version=VERSION,
        prompts=hashlib.sha256(
            json.dumps([RULE, PLAN, LABEL, CHECK]).encode()
        ).hexdigest(),
        models=MODELS,
    )
    dst = (
        client.root
        / hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]
    )
    print("tasks", len(tasks), "mode", "online" if limit else "offline", "results", dst)
    if task_id and not any(t["id"] == task_id for t in tasks):
        raise SystemExit("Unknown task")
    if limit and not (dst / "manifest.json").exists():
        write(dst / "manifest.json", dict(spec, created_by=RELEASE))
    attempted = errors = 0
    for t in tasks:
        uid = t["id"]
        if task_id and uid != task_id:
            continue
        if attempted >= count:
            break
        dest = dst / (uid + ".json")
        if limit and (
            dest.exists()
            or any(
                (d / (uid + ".json")).exists()
                or (d / "review" / (uid + ".json")).exists()
                for d in client.legacy
            )
        ):
            continue
        print("task", uid)
        attempted += 1

        def ask(role: str, instruction: str, payload: dict) -> dict:
            reply = client.ask(uid, role, instruction, payload)
            if details:
                inspect_reply(role, instruction, payload, reply)
            return reply

        try:
            result = annotate(t, ask, MODELS)
        except Missing as e:
            print("next uncached", e)
            continue
        except json.JSONDecodeError:
            raise SystemExit("Invalid JSON. Check local cache and responses.")
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            result = dict(id=uid, meta=dict(queue="review", reason=str(e)[:150]))
            errors += 1
        print(result["meta"]["queue"], result["meta"].get("reason", ""))
        if limit:
            result["meta"]["release"] = RELEASE
            write(dest, result)
        if errors >= 2:
            raise SystemExit("Two validation failures; paused.")
    print("attempted", attempted, "session USD", round(client.spent, 6))


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=RELEASE)
    sub = parser.add_subparsers(dest="action", required=True)
    import multi

    multi.register(sub)
    p = sub.add_parser(
        "audit-agent", help="Offline frozen-call overlap and leakage audit"
    )
    p.add_argument("archive", type=Path)
    p.add_argument("--exclude", type=Path)
    p = sub.add_parser("prepare")
    p.add_argument("input", type=Path)
    p.add_argument("pool", type=Path)
    p = sub.add_parser(
        "collect", help="Public query retrieval with mandatory pilot review"
    )
    p.add_argument("input", type=Path)
    p.add_argument("pool", type=Path)
    p.add_argument("--approve")
    p.add_argument("--max-searches", type=int, default=100)
    for name in ("inspect", "run"):
        p = sub.add_parser(name)
        p.add_argument("pool", type=Path)
        p.add_argument("--task")
        p.add_argument("--count", type=int, default=1)
        if name == "run":
            p.add_argument("--stop-usd", type=float, required=True)
        else:
            p.add_argument(
                "--details",
                action="store_true",
                help="Local only: show needs, kinds, claims, quote checks and risks. Requires --task.",
            )
    args = parser.parse_args()
    if args.action == "multi":
        return multi.run(args)
    if getattr(args, "details", False) and not args.task:
        parser.error("--details requires --task")
    if args.action == "audit-agent":
        from agent_audit import audit

        print(
            json.dumps(audit(args.archive, args.exclude), ensure_ascii=False, indent=2)
        )
        return
    if args.action == "collect":
        from retrieval import collect

        if args.max_searches < 1:
            parser.error("Positive search cap required")
        try:
            return collect(args.input, args.pool, args.approve, args.max_searches)
        except ValueError as e:
            parser.error(str(e))
    if args.action == "prepare":
        return build(args.input, args.pool)
    if args.count < 1:
        parser.error("count must be positive")
    if args.action == "run" and not 0 < args.stop_usd < 1e6:
        parser.error("invalid soft limit")
    run(
        args.pool,
        getattr(args, "stop_usd", 0),
        args.count,
        args.task,
        getattr(args, "details", False),
    )


if __name__ == "__main__":
    main()
