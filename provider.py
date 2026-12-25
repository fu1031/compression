"""One shared cache per pool. Legacy directories are read-only."""

import getpass, hashlib, json, os, re
from pathlib import Path
from urllib import request, error
import label
from common import Row, rows

URL = "https://openrouter.ai/api/v1/chat/completions"
MODELS = {"A": "openai/gpt-5.5", "B": "anthropic/claude-opus-4.8"}


class Missing(Exception):
    pass


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise SystemExit("Redirect blocked")


def write(path: Path, obj: Row) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def body_for(role: str, instruction: str, payload: Row) -> bytes:
    """Keep serialized request identical to the original OpenRouter client."""
    return json.dumps(
        dict(
            model=MODELS[role],
            messages=[
                dict(role="system", content=label.RULE + instruction),
                dict(role="user", content=json.dumps(payload, ensure_ascii=False)),
            ],
            max_tokens=(
                2048
                if instruction == label.PLAN or instruction.startswith("[needs]")
                else 8192
            ),
            provider=dict(
                data_collection="deny", max_price=dict(prompt=5, completion=30)
            ),
        ),
        ensure_ascii=False,
    ).encode()


class Client:
    def __init__(self, pool: Path, limit: float):
        self.root = pool / "annotations"
        self.legacy = list(pool.glob("openrouter_*"))
        self.limit = limit
        self.spent = 0.0
        self.token = None
        self.ledger = self.root / "usage.jsonl"
        self.paid = set()
        self.charged = set()
        for d in self.legacy + [self.root]:
            path = d / "usage.jsonl"
            if not path.exists():
                continue
            for row in rows(path):
                if d == self.root:
                    self.charged.add(row["hash"])
                else:
                    self.paid.add((row["task"], row["model"], row["step"]))

    def ask(self, task: str, role: str, instruction: str, payload: Row) -> Row:
        step = (
            "plan"
            if instruction == label.PLAN or instruction.startswith("[needs]")
            else (
                "check"
                if instruction == label.CHECK or instruction.startswith("[verify]")
                else "extract"
            )
        )
        body = body_for(role, instruction, payload)
        key = hashlib.sha256(body).hexdigest()
        for d in [self.root] + self.legacy:
            target = d / "cache" / (key + ".json")
            if target.exists():
                print(role, step, "cache HIT")
                return json.loads(target.read_text(encoding="utf8"))
        if (task, MODELS[role], step) in self.paid or key in self.charged:
            raise SystemExit(
                f"{role} {step}: usage recorded but no matching cache. Blocked to prevent repeat charges."
            )
        if not self.limit:
            raise Missing(role + " " + step)
        if self.spent >= self.limit:
            raise SystemExit("Soft budget reached.")
        if self.token is None:
            self.token = os.getenv("OPENROUTER_API_KEY") or getpass.getpass(
                "OpenRouter key (hidden): "
            )
        if not self.token.strip():
            raise SystemExit("Missing key")
        print(role, step, flush=True)
        self.root.mkdir(exist_ok=True)
        # An interrupted request must be reconciled before retry.
        marker = self.root / (key + ".pending")
        try:
            marker.touch(exist_ok=False)
        except FileExistsError:
            raise SystemExit("Unresolved request. Check billing: " + str(marker))
        req = request.Request(
            URL,
            data=body,
            headers={
                "Authorization": "Bearer " + self.token.strip(),
                "Content-Type": "application/json",
            },
        )
        try:
            with request.build_opener(NoRedirect()).open(req, timeout=300) as r:
                res = json.load(r)
        except error.HTTPError as exc:
            raise SystemExit(f"HTTP {exc.code}. Check billing and {marker}. No retry.")
        cost = (res.get("usage") or {}).get("cost")
        write(self.root / "responses" / (key + ".json"), res)
        with self.ledger.open("a", encoding="utf8") as f:
            print(
                json.dumps(
                    dict(
                        task=task,
                        hash=key,
                        model=MODELS[role],
                        step=step,
                        cost=cost,
                        request=res.get("id"),
                    )
                ),
                file=f,
            )
        self.charged.add(key)
        if type(cost) not in (int, float) or cost < 0:
            raise SystemExit("Missing cost; inspect response.")
        self.spent += cost
        print(f"session USD {self.spent:.6f}", flush=True)
        msg = res["choices"][0]
        if msg.get("finish_reason") != "stop":
            raise SystemExit("Incomplete response; inspect saved response.")
        obj = json.loads(
            re.sub(r"^```(?:json)?\s*|\s*```$", "", msg["message"]["content"].strip())
        )
        if not isinstance(obj, dict):
            raise SystemExit("Invalid response.")
        write(self.root / "cache" / (key + ".json"), obj)
        marker.unlink()
        return obj
