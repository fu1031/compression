"""Multi-document Teacher v2 and conservative paired diagnostics."""

from common import Row, merge, require

EXTRACT = """[extract]根问题决定最终需求。先区分硬条件与检索提示，核对实体、版本、时间、否定、单位。精确值必须能从片段直接读取或推导。只用正文，禁止依赖标题或常识补全。逐项扫描每篇正文的每个位置，包括表格、摘要、正文中重复陈述同一事实的不同位置。每篇允许零条或多条路径。
输出 {"coverage":[{"need_id":"n1","claim":"完整结论","paths":[[{"doc":"d1","quote":"逐字核心原文","fact":"支持的事实"}]]}],"risk":""}。严格逐项对应。缺证时 claim="" 且 paths=[]。路径之间为或，路径内为与。例如导演姓名与其出生国可分处两篇，若又有一段直接说明电影导演的出生国，另列替代路径。路径不能混用不同实体或版本。仅局部有用的中间线索不能独自成路径。
quote是连续的最小充分语义片段，原文精确复制。每条路径都要尝试删除无关句、句首背景、句尾附加信息。若前段说明主体，后段提供数值，中间是无关活动，请在同一路径列两段，勿整段包入。保留必要的主语、别名绑定、谓词、适用范围，不能只摘答案。完整上下文由程序另存。相同短语在文中多次出现时可以给出从1开始的 occurrence 指定位置，禁止猜坐标。再次反向寻找同篇不同位置的替代证据，尤其正文与资料卡。不得列已有路径的冗余超集。歧义、时间冲突、需求遗漏或无法完整核查写 risk。"""
AXES = ("needs", "entailment", "binding", "minimality", "alternatives", "missing")
VERIFY = """[verify]对照用户问题和原文审核候选标注。仅看选中核心片段能否推出结论，再查全文是否遗漏别的路径。对每篇逐段尝试删去无关背景、内部插句和多余上下文；检查简称、同名实体、单位和版本绑定。主动寻找同篇第二处独立证据和跨篇替代，不按每篇最多一条限制。检查缺证、时间冲突和候选路径混用。只返回 {"scores":{"needs":"pass","entailment":"pass","binding":"pass","minimality":"pass","alternatives":"pass","missing":"pass"},"issues":[]}。每维只能 pass、fail、uncertain。分别检查需求完整、语义充分、实体及条件、片段与路径最小性、替代路径召回、缺证判定。每个非pass维度须在issues中给出具体文档和反例或原因，格式为字符串数组。仅结论正确不能全通过。"""


def accept(v: Row) -> None:
    scores = v["scores"]
    require(
        isinstance(scores, dict) and set(scores) == set(AXES),
        "invalid judge dimensions",
    )
    require(
        all(scores[a] == "pass" for a in AXES) and v["issues"] == [], "review rejected"
    )


def locate(text: str, quote: str, occurrence: int | None) -> int:
    require(isinstance(quote, str) and quote.strip(), "empty quote")
    require(
        occurrence is None
        or (type(occurrence) is int and 1 <= occurrence <= len(text)),
        "invalid occurrence",
    )
    start = -1
    for _ in range(occurrence or 1):
        start = text.find(quote, start + 1)
        require(start >= 0, "absent quote")
    require(
        occurrence is not None or text.find(quote, start + 1) < 0, "ambiguous quote"
    )
    return start


def metrics(ev: Row) -> Row:
    """Diagnostics only. Counting shorter annotations is not a semantic score."""
    units = ev["evidence_units"]
    by_need = {}
    for c in ev["coverage"]:
        lengths = []
        docs = set()
        counts = {}
        for path in c["satisfied_by"]:
            spans = merge(
                (units[k]["doc_id"], units[k]["start"], units[k]["end"]) for k in path
            )
            lengths.append(sum(b - a for _, a, b in spans))
            sources = {d for d, _, _ in spans}
            docs.update(sources)
            if len(sources) == 1:
                d = next(iter(sources))
                counts[d] = counts.get(d, 0) + 1
        by_need[c["need_id"]] = dict(
            paths=len(lengths),
            documents=len(docs),
            shortest=min(lengths, default=None),
            longest=max(lengths, default=None),
            same_doc_alternatives=sorted(d for d, n in counts.items() if n > 1),
        )
    return by_need


def probe(ev: Row, docs: list[Row], value: str) -> list[str]:
    """Which needs have a complete path within the supplied retained intervals?"""
    lengths = {d["id"]: len(d["text"]) for d in docs}
    spans = []
    for part in value.split(","):
        doc, left, right = part.rsplit(":", 2)
        a, b = int(left), int(right)
        require(doc in lengths and 0 <= a < b <= lengths[doc], "probe out of range")
        spans.append((doc, a, b))
    kept = merge(spans)
    hit = {
        uid
        for uid, u in ev["evidence_units"].items()
        if any(
            d == u["doc_id"] and a <= u["start"] and b >= u["end"] for d, a, b in kept
        )
    }
    return [
        c["need_id"]
        for c in ev["coverage"]
        if any(set(p) <= hit for p in c["satisfied_by"])
    ]


RESOLVE = (
    VERIFY
    + """
附加任务：proposal 中有多个可能的引用位置。locations 的引用编号从1开始，按 coverage、路径、片段顺序展开。对每处结合原文和同路径其他片段，选择能正确绑定实体、时间和事实的位置。仅重复出现不构成支持，不能仅按先后猜测。若多个位置等价，任选一个并指出遗漏的替代证据；无法判断时填null并标binding为uncertain。按选定位置审核六维。额外返回 "occurrences":{"引用编号字符串":从1开始的出现序号或null}，仅含 locations 中所有编号。"""
)


def fragments(raw: Row):
    """Stable quote numbering, including unambiguous spans."""
    return [e for c in raw["coverage"] for path in c["paths"] for e in path]


def locations(task: Row, raw: Row) -> Row:
    docs = {d["id"]: d["text"] for d in task["docs"]}
    result = {}
    for index, e in enumerate(fragments(raw), 1):
        text = docs[e["doc"]]
        quote = e["quote"]
        try:
            locate(text, quote, e.get("occurrence"))
        except ValueError as exc:
            if str(exc) != "ambiguous quote":
                raise ValueError(f"quote {index} {e['doc']}: {exc}") from exc
            at = text.find(quote)
            choices = []
            while at >= 0:
                end = at + len(quote)
                choices.append(
                    dict(
                        occurrence=len(choices) + 1,
                        start=at,
                        end=end,
                        context=text[max(0, at - 28) : end + 28],
                    )
                )
                at = text.find(quote, at + 1)
            result[str(index)] = dict(doc=e["doc"], quote=quote, choices=choices)
    return result


def resolve(raw: Row, options: Row, answers: Row) -> Row:
    from copy import deepcopy

    require(
        isinstance(answers, dict) and set(answers) == set(options),
        "missing or extra resolution",
    )
    copy = deepcopy(raw)
    parts = fragments(copy)
    for idx, n in answers.items():
        require(
            type(n) is int and 1 <= n <= len(options[idx]["choices"]),
            f"unresolved quote {idx}",
        )
        parts[int(idx) - 1]["occurrence"] = n
    return copy
