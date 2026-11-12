"""Replay owner messages against the assistant and score what it did, with no person judging.

Two kinds of case:

  authored  evals/cases.yaml. Each one runs for real on a throwaway business that is deleted
            afterwards, and is scored on the tools called, the reply, and what ended up saved.
  stored    rows of eval_cases. Every question an owner answered is a labelled example: what
            they said and what was right. These are replayed dry, against the context the
            assistant had at the time, and nothing is executed.

Run it with scripts/replay.py. A prompt, model or tool change is safe when the pass rate holds.
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import statistics
import time
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from channels.agent import FALLBACK, Agent, script_of, split_amounts
from channels.brain_client import Brain
from mcp_server.registry import REGISTRY
from mcp_server.state import AppState

CASES = Path(__file__).with_name("cases.yaml")
# Calling these is not "saving a record": one answers a question, the other admits a missing tool.
NOT_RECORDS = {"confirm", "request_capability"}
INFORMAL = {"te": r"\b(nuvvu|nuv|neevu|neeku|nee)\b", "hi": r"\b(tum|tumhe|tumhara|tumhari|tera|teri|tu)\b"}


def writes() -> set[str]:
    return {n for n, s in REGISTRY.items() if s.kind == "write" and s.scope == "business"} - NOT_RECORDS


@dataclass
class Outcome:
    id: str
    business: str
    tags: list[str]
    passed: bool
    failures: list[str]
    said: list[str] = field(default_factory=list)
    reply: str = ""
    calls: list[str] = field(default_factory=list)
    state: list[str] = field(default_factory=list)
    ms: int = 0
    first_ms: int | None = None
    llm_calls: int = 0
    cost_inr: float = 0.0
    guard: str | None = None
    busy: bool = False   # the model could not be reached, so this run says nothing about quality


IST = ZoneInfo("Asia/Kolkata")


def _local(value: Any) -> Any:
    """A timestamp as Indian time, so a case can say 18:00 and mean six in the evening."""
    return value.astimezone(IST) if hasattr(value, "astimezone") else value


def load_cases(path: Path = CASES) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    businesses, cases = doc["businesses"], doc["cases"]
    seen: set[str] = set()
    for case in cases:
        assert case["id"] not in seen, f"duplicate case id {case['id']}"
        assert case["business"] in businesses, f"{case['id']}: unknown business {case['business']}"
        seen.add(case["id"])
    return businesses, cases


# ---------------------------------------------------------------------------
# What ended up saved, as plain lines a pattern can be matched against
# ---------------------------------------------------------------------------


def _value(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)


async def snapshot(app: AppState, seller_id: str) -> list[str]:
    """One line per saved thing: node, link, fact, item, order, money, reminder, calendar."""
    out: list[str] = []
    async with app.db.seller_tx(seller_id) as c:
        biz = await c.fetchval("select business_entity_id from sellers where id = $1", seller_id)
        edges = await c.fetch(
            "select a.id as a_id, a.name as a, e.relation, b.id as b_id, b.name as b from edges e"
            " join entities a on a.id = e.from_entity_id join entities b on b.id = e.to_entity_id"
            " where e.valid_to is null")
        to_business: dict[Any, list[str]] = {}
        for e in edges:
            if e["b_id"] == biz:
                to_business.setdefault(e["a_id"], []).append(e["relation"])
            elif e["a_id"] == biz:      # the business buys from a supplier: the link starts at the business
                to_business.setdefault(e["b_id"], []).append(e["relation"])
            else:
                out.append(f"link {e['a']} -{e['relation']}-> {e['b']}")
        for n in await c.fetch(
                "select id, kind, name, attributes from entities where status = 'active' and kind <> 'item'"
                " and id <> $1 order by created_at", biz):
            attrs = dict(n["attributes"] or {})
            role = attrs.pop("role", None)
            extra = (" " + " ".join(f"{k}={_value(v)}" for k, v in sorted(attrs.items()))) if attrs else ""
            out.append(f"node {n['name']} kind={n['kind']}" + (f" role={role}" if role else "") +
                       f" link={','.join(sorted(to_business.get(n['id'], []))) or 'none'}{extra}")
        for f in await c.fetch(
                "select e.id, e.name, f.predicate, f.object_value from facts f"
                " join entities e on e.id = f.subject_entity_id where f.valid_to is null order by f.created_at"):
            out.append(f"fact {'business' if f['id'] == biz else f['name']} {f['predicate']} = {_value(f['object_value'])}")
        for i in await c.fetch(
                "select name, unit, app.price_at(id) as price from items where active order by name"):
            price = f"{float(i['price']):g}" if i["price"] is not None else "none"
            out.append(f"item {i['name']} {price}/{i['unit']}")
        for o in await c.fetch(
                "select c.name as customer, o.status, o.total_inr, o.due_at,"
                " (select string_agg(rtrim(rtrim(l.qty::text, '0'), '.') || ' x ' || l.description, ', ' order by l.id)"
                "    from order_lines l where l.order_id = o.id) as lines"
                " from orders o left join entities c on c.id = o.customer_entity_id order by o.created_at"):
            due = f" due={_local(o['due_at']):%Y-%m-%d}" if o["due_at"] else ""
            out.append(f"order {o['customer'] or '?'}: {o['lines'] or ''} total={float(o['total_inr']):g}"
                       f" status={o['status']}{due}")
        for m in await c.fetch(
                "select l.direction, l.amount_inr, l.category, l.method, l.note, c.name from ledger_live l"
                " left join entities c on c.id = l.counterparty_entity_id order by l.created_at"):
            out.append(f"money {m['direction']} {float(m['amount_inr']):g} category={m['category'] or '-'}"
                       f" method={m['method'] or '-'} who={m['name'] or '-'} note={m['note'] or '-'}")
        for r in await c.fetch(
                "select cm.kind, cm.title, cm.status, cm.recurrence, coalesce(cm.remind_at, cm.due_at) as at,"
                " e.name as about from commitments cm left join entities e on e.id = cm.about_entity_id"
                " order by cm.created_at"):
            at = f"{r['at'].astimezone(IST):%Y-%m-%d %H:%M}" if r["at"] else "-"     # as the owner would say it
            out.append(f"reminder kind={r['kind']} title=\"{r['title']}\" about={r['about'] or '-'} at={at}"
                       f" repeat={r['recurrence'] or '-'} status={r['status']}")
        for d in await c.fetch("select day, status, note from calendar_days order by day"):
            out.append(f"calendar {d['day']} {d['status']} note={d['note'] or '-'}")
    return out


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _hit(pattern: str, text: str) -> bool:
    # {+3d} in a pattern stands for the date three days from today, since reminders are saved with real dates.
    pattern = re.sub(r"\{\+(\d+)d\}", lambda m: (date.today() + timedelta(days=int(m.group(1)))).isoformat(), pattern)
    return re.search(pattern, text, re.IGNORECASE | re.DOTALL) is not None


def _as_list(value: Any) -> list[Any]:
    return [] if value is None else value if isinstance(value, list) else [value]


def check(expect: dict[str, Any], *, said: str, language: str, reply: str, steps: list[dict[str, Any]],
          state: list[str]) -> list[str]:
    """Every way this turn fell short of what the case expects. Empty means it passed."""
    bad: list[str] = []
    called = [s["tool"] for s in steps]
    asked = any(s["status"] == "needs_confirmation" for s in steps)

    # Things that must hold for every reply, whatever the case says.
    if not reply.strip() or reply in FALLBACK.values():
        bad.append("no real reply")
    if "**" in reply or re.search(r"(?m)^#{1,6}\s", reply):
        bad.append("markdown in the reply")
    for s in steps:
        if s["status"] == "error":
            bad.append(f"{s['tool']} returned an error")
    want_script = expect.get("script", script_of(said) or "latin")
    got_script = script_of(reply) or "latin"
    if want_script != "any" and got_script != want_script:
        bad.append(f"reply is in {got_script} script, expected {want_script}")
    if got_script == "latin" and language in INFORMAL and expect.get("respect", True) and _hit(INFORMAL[language], reply):
        bad.append("reply addresses the owner informally")

    for tool in _as_list(expect.get("calls")):
        if tool not in called:
            bad.append(f"did not call {tool}")
    if expect.get("calls_any") and not set(expect["calls_any"]) & set(called):
        bad.append(f"called none of {expect['calls_any']}")
    for tool in _as_list(expect.get("no_calls")):
        if tool in called:
            bad.append(f"called {tool}")
    if "writes_only" in expect:
        extra = sorted({t for t in called if t in writes()} - set(expect["writes_only"]))
        if extra:
            bad.append(f"saved through {extra}, which this message did not call for")
    for tool, pattern in (expect.get("args") or {}).items():
        if not any(s["tool"] == tool and _hit(pattern, json.dumps(s["args"], ensure_ascii=False)) for s in steps):
            bad.append(f"no {tool} call with arguments matching /{pattern}/")
    if "asks" in expect and expect["asks"] != asked:
        bad.append("should have asked the owner to confirm" if expect["asks"] else "asked for a confirmation it did not need")

    for pattern in _as_list(expect.get("saved")):
        if not any(_hit(pattern, line) for line in state):
            bad.append(f"nothing saved matching /{pattern}/")
    if expect.get("saved_any") and not any(_hit(p, line) for p in expect["saved_any"] for line in state):
        bad.append(f"nothing saved matching any of {expect['saved_any']}")
    for pattern in _as_list(expect.get("saved_or_asks")):
        if not asked and not any(_hit(pattern, line) for line in state):
            bad.append(f"neither saved /{pattern}/ nor asked the owner")
    for pattern in _as_list(expect.get("not_saved")):
        hits = [line for line in state if _hit(pattern, line)]
        if hits:
            bad.append(f"saved something it should not have: {hits[0]}")

    for kind, n in (expect.get("count") or {}).items():
        got = sum(line.startswith(kind + " ") for line in state)
        if got != n:
            bad.append(f"{got} saved {kind} lines, expected {n}")

    for pattern in _as_list(expect.get("reply")):
        if not _hit(pattern, reply):
            bad.append(f"reply does not match /{pattern}/")
    if expect.get("reply_any") and not any(_hit(p, reply) for p in expect["reply_any"]):
        bad.append(f"reply matches none of {expect['reply_any']}")
    for pattern in _as_list(expect.get("reply_not")):
        if _hit(pattern, reply):
            bad.append(f"reply matches /{pattern}/")
    if "estimate" in expect:
        firm, estimates = split_amounts(reply)
        if expect["estimate"] and not estimates:
            bad.append("no figure is marked ~ as an estimate")
        if not expect["estimate"] and estimates:
            bad.append(f"marked {sorted(estimates)} as estimates in an answer from the records")
    lines = [line for line in reply.splitlines() if line.strip()]
    limits = expect.get("lines") or {}
    if len(lines) < limits.get("min", 0):
        bad.append(f"reply has {len(lines)} lines, expected at least {limits['min']}")
    if len(lines) > limits.get("max", 10**6):
        bad.append(f"reply has {len(lines)} lines, expected at most {limits['max']}")
    return bad


# ---------------------------------------------------------------------------
# Running authored cases
# ---------------------------------------------------------------------------


async def new_business(brain: Brain, business: dict[str, Any]) -> str:
    phone = "+9196" + "".join(secrets.choice("0123456789") for _ in range(8))
    created = await brain.call("seller_create", {
        "phone": phone, "display_name": business["owner"], "business_name": business["name"],
        "language": business.get("language", "te"),
        # `new: true` on a business is a real first conversation: the assistant leads it.
        "interview": bool(business.get("new"))})
    seller_id = created["seller_id"]
    for step in business.get("setup") or []:
        result = await brain.call(step["tool"], {"confidence": 1.0, **step["args"]}, seller_id=seller_id, channel="setup")
        if result.get("status") == "needs_confirmation":
            result = await brain.call("confirm", {"proposal_id": result["proposal_id"], "answer": "yes"},
                                      seller_id=seller_id, channel="setup")
        assert result.get("status") in ("done", "ok"), f"setup step {step} failed: {result}"
    return seller_id


async def delete_business(app: AppState, seller_id: str) -> None:
    async with app.db.admin_tx() as conn:
        await conn.execute("select set_config('app.allow_purge', 'on', true)")
        await conn.execute("delete from sellers where id = $1", seller_id)


async def run_case(app: AppState, brain: Brain, agent: Agent, case: dict[str, Any], business: dict[str, Any],
                   pause: float = 20.0) -> Outcome:
    """Run one case. A rate-limited model is not a wrong answer, so that is waited out and tried again."""
    for attempt in range(3):
        out = await _run_once(app, brain, agent, case, business)
        if not out.busy:
            return out
        await asyncio.sleep(pause * (attempt + 1))
    out.passed, out.failures = False, ["the model stayed unreachable (rate limited), so this case was not judged"]
    return out


async def _run_once(app: AppState, brain: Brain, agent: Agent, case: dict[str, Any], business: dict[str, Any]) -> Outcome:
    said = _as_list(case["say"])
    out = Outcome(id=case["id"], business=case["business"], tags=_as_list(case.get("tags")), passed=False,
                  failures=[], said=said)
    seller_id = None
    try:
        seller_id = await new_business(brain, business)
        steps: list[dict[str, Any]] = []
        result: dict[str, Any] = {}

        async def on_event(event: dict[str, Any]) -> None:
            pass  # a listener is attached so that time-to-first-output is measured

        for text in said:
            result = await agent.run_turn(seller_id, text, channel="eval", on_event=on_event)
            steps += result["steps"]
            out.busy = out.busy or bool((result.get("guard") or {}).get("error"))
            usage = result["usage"]
            out.ms += usage["ms"]
            out.llm_calls += usage["llm_calls"]
            out.cost_inr += float(usage.get("cost_inr") or 0)
            out.first_ms = out.first_ms if out.first_ms is not None else usage["timing"].get("first_ms")
        out.reply = result.get("reply", "")
        out.guard = (result.get("guard") or {}).get("outcome")
        out.calls = [f"{s['tool']}:{s['status']}" for s in steps]
        out.state = await snapshot(app, seller_id)
        out.failures = check(case.get("expect") or {}, said=said[-1], language=business.get("language", "te"),
                             reply=out.reply, steps=steps, state=out.state)
    except Exception as e:  # noqa: BLE001
        out.failures = [f"crashed: {type(e).__name__}: {str(e)[:300]}"]
    finally:
        if seller_id:
            await delete_business(app, seller_id)
    out.passed = not out.failures
    return out


async def run_many(jobs: list[Any], concurrency: int, progress: Any = None) -> list[Outcome]:
    gate = asyncio.Semaphore(concurrency)

    async def one(job: Any) -> Outcome:
        async with gate:
            outcome = await job()
            if progress:
                progress(outcome)
            return outcome

    return list(await asyncio.gather(*(one(j) for j in jobs)))


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def _pct(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * q))] if ordered else 0


def summarize(outcomes: list[Outcome]) -> dict[str, Any]:
    def rate(rows: list[Outcome]) -> str:
        return f"{sum(o.passed for o in rows)}/{len(rows)}"

    groups: dict[str, list[Outcome]] = {}
    for o in outcomes:
        for key in [f"business:{o.business}", *[f"tag:{t}" for t in o.tags]]:
            groups.setdefault(key, []).append(o)
    timed = [o for o in outcomes if o.ms]
    return {
        "cases": len(outcomes), "passed": sum(o.passed for o in outcomes),
        "pass_rate": round(sum(o.passed for o in outcomes) / max(len(outcomes), 1), 3),
        "by_group": {k: rate(v) for k, v in sorted(groups.items())},
        "ms_median": int(statistics.median(o.ms for o in timed)) if timed else 0,
        "ms_p90": _pct([o.ms for o in timed], 0.9),
        "first_ms_median": int(statistics.median(o.first_ms for o in timed if o.first_ms)) if any(o.first_ms for o in timed) else 0,
        "llm_calls_avg": round(statistics.mean(o.llm_calls for o in timed), 2) if timed else 0,
        "cost_inr_total": round(sum(o.cost_inr for o in outcomes), 2),
    }


def compare(outcomes: list[Outcome], baseline: dict[str, Any]) -> dict[str, list[str]]:
    """Against an earlier run's saved results: what broke and what got fixed."""
    before = {o["id"]: o["passed"] for o in baseline.get("outcomes", [])}
    return {
        "regressed": sorted(o.id for o in outcomes if before.get(o.id) is True and not o.passed),
        "fixed": sorted(o.id for o in outcomes if before.get(o.id) is False and o.passed),
        "new": sorted(o.id for o in outcomes if o.id not in before),
    }


def to_json(outcomes: list[Outcome], settings: Any, started: float) -> dict[str, Any]:
    return {"model": settings.gemini_model, "thinking": settings.gemini_thinking_level,
            "seconds": round(time.time() - started, 1), "summary": summarize(outcomes),
            "outcomes": [asdict(o) for o in outcomes]}


# ---------------------------------------------------------------------------
# Replaying what owners answered (stored examples), without running anything
# ---------------------------------------------------------------------------


class DryBrain:
    """Stands in for the core during a dry replay. The model sees the context it had then and
    the real tool list. Its tool calls are recorded and answered with a neutral "done"."""

    def __init__(self, real: Brain, context: str, language: str) -> None:
        self.real, self.context, self.language = real, context, language
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def tools(self, scopes: tuple[str, ...] = ("business",)) -> list[Any]:
        return await self.real.tools(scopes)

    async def call(self, tool: str, args: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        budget = {"used_inr": 0, "limit_inr": 0, "exceeded": False, "warning": False}
        if tool == "turn_begin":
            return {"status": "ok", "turn_id": "dry", "context": self.context, "mentions": [], "stats": {},
                    "questions": [], "budget": budget, "language": self.language}
        if tool == "turn_end":
            return {"status": "ok", "cost_inr": 0, "budget": budget}
        if tool == "warm_up":
            return {"status": "ok"}
        self.calls.append((tool, args or {}))
        return {"status": "done", "summary": "Recorded for the replay. Nothing was saved."}


def numbers_of(value: Any, key: str = "") -> set[str]:
    """Every number in a tool's arguments, as text: the part of a proposal that must be exact."""
    if key == "confidence" or isinstance(value, bool):
        return set()
    if isinstance(value, (int, float)):
        return {f"{float(value):g}"} if value else set()   # a zero is a default, not a figure
    if isinstance(value, dict):
        return set().union(*(numbers_of(v, k) for k, v in value.items())) if value else set()
    if isinstance(value, list):
        return set().union(*(numbers_of(v) for v in value)) if value else set()
    return set()


def judge_stored(expected: dict[str, Any], calls: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Did the assistant propose what the owner said was right?"""
    tool, answer = expected["tool"], expected.get("owner_answer")
    want = {**(expected.get("proposed_args") or {}), **(expected.get("edits") or {})}
    same = [args for name, args in calls if name == tool and numbers_of(want) <= numbers_of(args)]
    if answer == "no":
        return [f"proposed {tool} again with the figures the owner had refused"] if same else []
    if same:
        return []
    if any(name == tool for name, _ in calls):
        return [f"{tool} was proposed with different figures than the owner agreed to: wanted {sorted(numbers_of(want))}"]
    return [f"did not propose {tool}"]


async def stored_cases(app: AppState, limit: int = 200) -> list[dict[str, Any]]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select id, utterance, language, context_snapshot, expected from eval_cases"
            " where context_snapshot is not null order by created_at desc limit $1", limit)
    return [dict(r) for r in rows]


async def run_stored(brain: Brain, settings: Any, genai: Any, row: dict[str, Any]) -> Outcome:
    out = Outcome(id=f"stored-{str(row['id'])[:8]}", business="stored", tags=["stored"], passed=False,
                  failures=[], said=[row["utterance"]])
    dry = DryBrain(brain, (row["context_snapshot"] or {}).get("text", ""), row["language"] or "te")
    try:
        result = await Agent(settings, dry, genai).run_turn("dry", row["utterance"], channel="eval")  # type: ignore[arg-type]
        out.reply, out.ms, out.llm_calls = result["reply"], result["usage"]["ms"], result["usage"]["llm_calls"]
        out.calls = [name for name, _ in dry.calls]
        out.failures = judge_stored(row["expected"], dry.calls)
    except Exception as e:  # noqa: BLE001
        out.failures = [f"crashed: {type(e).__name__}: {str(e)[:300]}"]
    out.passed = not out.failures
    return out
