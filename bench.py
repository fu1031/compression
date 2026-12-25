"""Single CLI for presearch evidence annotation."""

import argparse, hashlib, json, os
from pathlib import Path
from functools import partial
from common import rows
from label import annotate, VERSION, RULE, PLAN, LABEL, CHECK
from prepare import build
from provider import Client, MODELS, Missing, write

RELEASE = "2.0.1"
SCHEMA = "one-key-per-need-v1.1"


def run(pool: Path, limit: float, count: int, task_id: str | None) -> None:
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
        try:
            result = annotate(t, partial(client.ask, uid), MODELS)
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
    p = sub.add_parser("prepare")
    p.add_argument("input", type=Path)
    p.add_argument("pool", type=Path)
    for name in ("inspect", "run"):
        p = sub.add_parser(name)
        p.add_argument("pool", type=Path)
        p.add_argument("--task")
        p.add_argument("--count", type=int, default=1)
        if name == "run":
            p.add_argument("--stop-usd", type=float, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        return build(args.input, args.pool)
    if args.count < 1:
        parser.error("count must be positive")
    if args.action == "run" and not 0 < args.stop_usd < 1e6:
        parser.error("invalid soft limit")
    run(args.pool, getattr(args, "stop_usd", 0), args.count, args.task)


if __name__ == "__main__":
    main()
