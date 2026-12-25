"""Frozen pool annotation. Model outputs remain drafts, including verified ones."""

import argparse, hashlib, json, math, re
from pathlib import Path
from common import Row, rows, require
import rubric
from provider import Client, MODELS, write

VERSION = "multi-v1"
PLAN = """[needs]仅根据根问题生成最少的可检验的最终信息需求，不猜答案，不拆出中间实体作为独立需求，不增加背景常识。保留所有条件。比较题列出须比较的量。第一版仅支持全部关键需求都要满足的封闭问题。多解、歧义、开放题、依赖缺失背景在 risk 说明。严格输出 {"needs":[{"id":"n1","role":"key","text":"待确定的事实"}],"risk":""}，id从n1连续编号，role只允许key或auxiliary。"""
FIND = """[extract]逐项检查全部正文。仅从原文证明每项需求，标题不能作证。输出 {"coverage":[{"need_id":"n1","claim":"带条件结论","paths":[[{"doc":"d1","quote":"完整原文","fact":"该段支持的事实"}]]}],"risk":""}。严格一项对应一个need_id。穷尽可替代最小充分路径，不得枚举冗余超集。路径之间为或，路径内为与。例如电影导演出生国可由d1说明导演为甲，d2说明同一甲出生于乙国，两段放在同一路径；若d3直接说明该导演出生于乙国，另列单段路径。不得将同名不同实体或不同版本混拼。每段逐字复制text中唯一定位的连续原文，保留主语、时间、单位和否定。缺证时claim为空字符串且paths=[]。冲突、时间不明、实体不确定、跨需求不兼容、遗漏需求、无法完整检查等写risk，无风险用空字符串。"""
VERIFY = """[verify]独立审计。先核对根问题需要什么，再逐篇检查正文，重新推断答案。逐项检查需求遗漏、实体和时间、所有路径的充分性与最小性、遗漏的替代路径、缺证判断、跨需求兼容性。仅答案出现不能算支持。歧义、冲突、不能确定、路径不完整一律拒绝。只输出 {"pass":true,"issues":[]} 或 {"pass":false,"issues":["具体问题和文档编号"]}。"""


def digest(obj: object) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def string(s: object) -> bool:
    return isinstance(s, str) and bool(s.strip())


def needs(plan: Row) -> list[Row]:
    a = plan["needs"]
    require(isinstance(a, list) and a, "empty needs")
    for i, n in enumerate(a, 1):
        require(
            n["id"] == f"n{i}"
            and n["role"] in ("key", "auxiliary")
            and string(n["text"]),
            "invalid need",
        )
    require(
        any(n["role"] == "key" for n in a)
        and len({n["text"].strip() for n in a}) == len(a),
        "missing key or duplicate",
    )
    return a


def compile_paths(task: Row, plan: Row, raw: Row) -> Row:
    """Check references, offsets and structural minimality. Entailment requires review."""
    ns = needs(plan)
    docs = {d["id"]: d["text"] for d in task["docs"]}
    require(len(docs) == len(task["docs"]) > 0, "duplicate or missing doc")
    units = {}
    out = []
    cs = raw["coverage"]
    require(
        isinstance(cs, list)
        and len(cs) == len(ns)
        and {c["need_id"] for c in cs} == {n["id"] for n in ns},
        "need ids",
    )
    for c in cs:
        groups = c["paths"]
        paths = []
        sizes = []
        require(
            isinstance(groups, list)
            and (string(c["claim"]) if groups else c["claim"] == ""),
            "claim or paths",
        )
        for group in groups:
            require(isinstance(group, list) and group, "empty path")
            ids = []
            sources = set()
            for e in group:
                doc = e["doc"]
                text = docs[doc]
                quote = e["quote"]
                require(string(e["fact"]), "empty fact")
                start = rubric.locate(text, quote, e.get("occurrence"))
                uid = f"{doc}@{start}-{start+len(quote)}"
                require(uid not in ids, "duplicate span")
                units[uid] = dict(
                    doc_id=doc, start=start, end=start + len(quote), quote=quote
                )
                ids.append(uid)
                sources.add(doc)
            require(
                all(not (set(ids) <= set(p) or set(p) <= set(ids)) for p in paths),
                "duplicate or nonminimal path",
            )
            paths.append(ids)
            sizes.append(len(sources))
        out.append(
            dict(
                need_id=c["need_id"],
                claim=c["claim"],
                status="supported" if paths else "unretrieved",
                satisfied_by=paths,
                min_docs=min(sizes, default=None),
                facts=[[e["fact"] for e in g] for g in groups],
            )
        )
    return dict(
        question_id=task["id"],
        pool_version=digest(task["docs"]),
        evidence_units=units,
        coverage=out,
    )


def annotate(
    t: Row, client: Client, record: Row, *, v2: bool = False, frozen: Row | None = None
) -> None:
    q = {"question": t["question"]}
    k = t["id"]
    record["stage"] = "needs"
    p = record["plan"] = frozen if frozen is not None else client.ask(k, "A", PLAN, q)
    require(p["risk"] == "", "needs risk")
    payload = dict(
        **q, needs=needs(p), docs=[dict(id=d["id"], text=d["text"]) for d in t["docs"]]
    )
    record["stage"] = "extract"
    raw = record["raw"] = client.ask(k, "A", rubric.EXTRACT if v2 else FIND, payload)
    record["evidence"] = compile_paths(t, p, raw)
    if v2:
        attach_context(t, record)
    require(raw["risk"] == "", "evidence risk")
    record["stage"] = "verify"
    v = record["verification"] = client.ask(
        k, "B", rubric.VERIFY if v2 else VERIFY, dict(**payload, proposal=raw)
    )
    if v2:
        rubric.accept(v)
    else:
        require(v["pass"] is True and v["issues"] == [], "review rejected")
    record["status"] = (
        "verified_draft"
        if any(
            c["satisfied_by"]
            and c["need_id"] in {n["id"] for n in p["needs"] if n["role"] == "key"}
            for c in record["evidence"]["coverage"]
        )
        else "no_key_evidence"
    )


def attach_context(t: Row, record: Row) -> None:
    if "evidence" in record:
        docs = {d["id"]: d["text"] for d in t["docs"]}
        for u in record["evidence"]["evidence_units"].values():
            text = docs[u["doc_id"]]
            u["context_span"] = [max(0, u["start"] - 60), min(len(text), u["end"] + 60)]


def recover(
    t: Row, saved: Row, dest: Path, frozen: Row, client: Client, send: bool, report
) -> None:
    """Repair a saved multi-v2 first task without any Teacher request."""
    k = t["id"]
    require(
        saved.get("question_id") == k
        and saved.get("question") == t["question"]
        and saved.get("plan") == frozen
        and saved.get("version") == "multi-v2"
        and saved.get("error") == "ambiguous quote",
        "expected matching ambiguous v2 draft",
    )
    raw = saved["raw"]
    out = (
        dest
        / "recovery"
        / (digest([saved, rubric.RESOLVE, MODELS])[:16])
        / (k + ".json")
    )
    if out.is_file():
        rec = json.loads(out.read_text(encoding="utf8"))
    else:
        options = rubric.locations(t, raw)
        require(options, "no unresolved quote")
        for idx, x in options.items():
            print("quote", idx, x["doc"], repr(x["quote"]))
            for c in x["choices"]:
                print(c["occurrence"], c["start"], c["end"], repr(c["context"]))
        if not send:
            print("offline; source unchanged; no API calls")
            return
        require(raw["risk"] == "", "Teacher flagged risk, inspect raw locally")
        payload = dict(
            question=t["question"],
            needs=needs(frozen),
            docs=[dict(id=d["id"], text=d["text"]) for d in t["docs"]],
            proposal=raw,
            locations=options,
        )
        v = client.ask(k, "B", rubric.RESOLVE, payload)
        rec = dict(
            question_id=k,
            question=t["question"],
            version="multi-v2-recovery",
            plan=frozen,
            status="review",
            source_digest=digest(saved),
            verification=v,
            models=MODELS,
        )
        try:
            rec["raw"] = rubric.resolve(raw, options, v.get("occurrences"))
            rec["evidence"] = compile_paths(t, frozen, rec["raw"])
            attach_context(t, rec)
            rubric.accept(v)
            keys = {n["id"] for n in frozen["needs"] if n["role"] == "key"}
            rec["status"] = (
                "verified_draft"
                if any(
                    c["need_id"] in keys and c["satisfied_by"]
                    for c in rec["evidence"]["coverage"]
                )
                else "no_key_evidence"
            )
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            rec["error"] = str(exc)
        write(out, rec)
    if "evidence" in rec:
        report("candidate", rec["evidence"])
    print(rec["status"], rec.get("error", ""), rec["verification"], out)


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "multi", help="Frozen multi-document pilot. Offline unless --send is given."
    )
    p.add_argument("pool", type=Path)
    p.add_argument(
        "--v2", action="store_true", help="Use the new Teacher and six-axis reviewer"
    )
    p.add_argument(
        "--compare-first",
        action="store_true",
        help="Only task 1; use its existing v1 needs and print paired diagnostics. Implies --v2.",
    )
    p.add_argument(
        "--probe",
        action="append",
        default=[],
        help="Local --compare-first check: doc:start:end,doc:start:end. Repeat for independent cases.",
    )
    p.add_argument(
        "--recover-first",
        action="store_true",
        help="Show ambiguous positions in saved first v2 draft. With --send only B can be called.",
    )
    p.add_argument("--send", action="store_true")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--stop-usd", type=float, default=0)


def run(args: argparse.Namespace) -> None:
    require(
        1 <= args.count <= 30
        and math.isfinite(args.stop_usd)
        and (0 < args.stop_usd if args.send else args.stop_usd == 0),
        "check count and budget",
    )
    if args.recover_first:
        args.compare_first = True
    require(not args.probe or args.compare_first, "use --compare-first for probes")

    def report(name: str, ev: Row) -> None:
        print(name, rubric.metrics(ev))
        for value in args.probe:
            print(name, value, "covered", rubric.probe(ev, t["docs"], value))

    pool = args.pool
    tasks = rows(pool / "tasks.jsonl")
    require(len({t["id"] for t in tasks}) == len(tasks) > 0, "duplicate or empty pool")
    stamp = digest([VERSION, PLAN, FIND, VERIFY, MODELS, tasks])[:16]
    frozen = None
    v2 = args.v2 or args.compare_first
    if args.compare_first:
        require(args.count == 1, "comparison limited to task 1")
        t = tasks[0]
        require(re.fullmatch("[a-zA-Z0-9_-]+", t["id"]), "bad id")
        path = pool / "annotations" / stamp / (t["id"] + ".json")
        if not path.is_file():
            raise SystemExit(f"No matching v1 result at {path}. No API calls.")
        base = json.loads(path.read_text(encoding="utf8"))
        require(
            base["question_id"] == t["id"]
            and base["question"] == t["question"]
            and base["status"] == "verified_draft"
            and base["evidence"] == compile_paths(t, base["plan"], base["raw"]),
            "v1 mismatch",
        )
        report("baseline", base["evidence"])
        frozen = base["plan"]
    if v2:
        stamp = digest(
            ["multi-v2", PLAN, rubric.EXTRACT, rubric.VERIFY, MODELS, tasks]
        )[:16]
    dest = pool / "annotations" / stamp
    client = Client(pool, args.stop_usd)
    if args.recover_first:
        source = dest / (t["id"] + ".json")
        if not source.is_file():
            raise SystemExit(f"No saved v2 first draft at {source}; no requests sent")
        saved = json.loads(source.read_text(encoding="utf8"))
        return recover(t, saved, dest, frozen, client, args.send, report)
    pending = []
    for t in (tasks[:1] if args.compare_first else tasks):
        require(re.fullmatch("[a-zA-Z0-9_-]+", t["id"]), "bad id")
        if not (dest / (t["id"] + ".json")).exists():
            pending.append(t)
        elif args.compare_first:
            saved = json.loads((dest / (t["id"] + ".json")).read_text(encoding="utf8"))
            if "evidence" in saved:
                require(saved["plan"] == frozen, "needs changed; cannot compare")
                report("candidate", saved["evidence"])
            print(
                "saved",
                saved["status"],
                saved.get("comparison", {}),
                saved.get("verification", {}),
            )
    print(
        stamp,
        "total",
        len(tasks),
        "pending",
        len(pending),
        "mode",
        "online" if args.send else "offline",
    )
    if not args.send:
        return
    for t in pending[: args.count]:
        rec = dict(
            question_id=t["id"],
            question=t["question"],
            status="review",
            version="multi-v2" if v2 else VERSION,
            models=MODELS,
            aggregation="ALL",
        )
        try:
            annotate(t, client, rec, v2=v2, frozen=frozen)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            rec["error"] = str(e)
        if args.compare_first and "evidence" in rec:
            rec["comparison"] = dict(
                baseline=rubric.metrics(base["evidence"]),
                candidate=rubric.metrics(rec["evidence"]),
            )
            report("candidate", rec["evidence"])
            print(rec.get("verification", {}))
        write(dest / (t["id"] + ".json"), rec)
        for field in ("plan", "evidence"):
            if field in rec:
                folder = "needs" if field == "plan" else field
                write(
                    dest / folder / (t["id"] + ".json"),
                    dict(question_id=t["id"], status=rec["status"], data=rec[field]),
                )
        print(t["id"], rec["status"], rec.get("error", ""))
        if rec["status"] == "review":
            break
