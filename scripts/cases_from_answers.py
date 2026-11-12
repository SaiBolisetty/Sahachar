"""Turn answered questions into replay cases.

Every time an owner answers a confirmation (yes, no or an edit), `confirm` stores the sentence,
what was proposed and what the owner decided in `eval_cases`. This script reads those rows and
writes them as draft cases in the replay set's format, so real speech grows the test set.

    .venv/Scripts/python scripts/cases_from_answers.py                 # all businesses, last 90 days
    .venv/Scripts/python scripts/cases_from_answers.py --days 30 --business <seller id>

It writes evals/learned.yaml for review; nothing is merged into evals/cases.yaml by itself, because
a case needs a business block the harness can rebuild, and that is a human decision. Once a draft
has been read, given a real `business` from cases.yaml and marked `reviewed: true`:

    .venv/Scripts/python scripts/cases_from_answers.py --promote      # moves reviewed drafts into cases.yaml

Nothing here calls a model.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcp_server.state import AppState  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evals", "learned.yaml")
CASES = os.path.join(os.path.dirname(OUT), "cases.yaml")
NAME_FIELDS = ("counterparty", "customer", "person", "to", "about", "subject", "name", "item")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:28] or "case"


def expectation(row: dict) -> dict:
    """What a good assistant should do with this sentence, from what the owner decided."""
    expected = row["expected"] if isinstance(row["expected"], dict) else json.loads(row["expected"])
    tool, answer, edits = expected.get("tool"), expected.get("owner_answer"), expected.get("edits") or {}
    args = expected.get("proposed_args") or {}
    if answer == "no":
        return {"not_saved": [f"{kind} .*" for kind in ("money", "order") if tool in ("record_money", "record_order")] or ["node .*"],
                "asks": True, "note": "the owner declined: the assistant should have asked, or not proposed this"}
    out: dict = {"calls_any": [tool]}
    final = {**args, **edits}
    patterns = []
    for field in NAME_FIELDS:
        if isinstance(final.get(field), str) and final[field].strip():
            patterns.append(re.escape(final[field].strip()))
    amount = final.get("amount_inr")
    if tool == "record_money" and amount:
        out["saved_or_asks"] = [f"money {final.get('direction', 'in')} {int(float(amount)) if float(amount).is_integer() else amount}"
                                + (f".*who={patterns[0]}" if patterns else "")]
    elif tool == "record_order" and patterns:
        out["saved_or_asks"] = [f"order {patterns[0]}"]
    elif patterns:
        out["args"] = {tool: patterns[0]}
    if answer == "edit":
        out["note"] = "the owner corrected: " + ", ".join(f"{k} -> {v}" for k, v in edits.items())
    return out


def promote() -> int:
    """Drafts in learned.yaml marked reviewed: true, with a business the harness knows, are appended
    to cases.yaml (and taken out of learned.yaml). The set is loaded afterwards, so a bad case stops here."""
    from evals.harness import load_cases
    with open(OUT, encoding="utf-8") as fh:
        drafts = (yaml.safe_load(fh) or {}).get("cases") or []
    businesses, cases = load_cases()
    known = {c["id"] for c in cases}
    ready, kept, problems = [], [], []
    for d in drafts:
        if not d.get("reviewed"):
            kept.append(d)
            continue
        if d.get("business") not in businesses:
            problems.append(f"{d.get('id')}: business {d.get('business')!r} is not in cases.yaml")
            kept.append(d)
        elif d.get("id") in known:
            problems.append(f"{d.get('id')}: a case with this id exists already")
        else:
            ready.append({k: v for k, v in d.items() if k not in ("reviewed", "from")})
    for p in problems:
        print("  skipped", p)
    if not ready:
        print("nothing to promote: mark a draft `reviewed: true` and give it a business from cases.yaml")
        return 1
    with open(CASES, encoding="utf-8") as fh:
        text = fh.read().rstrip("\n") + "\n"
    for case in ready:
        block = yaml.safe_dump([case], allow_unicode=True, sort_keys=False, width=120, default_flow_style=None)
        text += "".join("  " + line + "\n" for line in block.rstrip("\n").split("\n"))
    with open(CASES, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    load_cases()                                   # raises on a duplicate id or an unknown business
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write("# Draft replay cases from owners' answers to confirmations. Review, give each a business the\n"
                 "# harness can rebuild, mark it reviewed: true, then run this script with --promote.\n")
        yaml.safe_dump({"cases": kept}, fh, allow_unicode=True, sort_keys=False, width=120)
    print(f"{len(ready)} case(s) moved into {CASES}: " + ", ".join(c["id"] for c in ready))
    return 0


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--business", default=None)
    ap.add_argument("--promote", action="store_true", help="move reviewed drafts from learned.yaml into cases.yaml")
    a = ap.parse_args()
    if a.promote:
        raise SystemExit(promote())
    state = await AppState.create()
    try:
        async with state.db.admin_tx() as conn:
            rows = await conn.fetch(
                "select c.id, c.seller_id, s.business_name, c.utterance, c.language, c.expected, c.created_at"
                " from eval_cases c left join sellers s on s.id = c.seller_id"
                " where c.created_at > now() - make_interval(days => $1) and ($2::uuid is null or c.seller_id = $2)"
                " order by c.created_at", a.days, a.business)
    finally:
        await state.close()
    cases = []
    seen: set[str] = set()
    for r in rows:
        key = (r["utterance"] or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        cases.append({
            "id": f"learned-{slug(key)}-{str(r['id'])[:4]}",
            "business": f"<{r['business_name'] or 'business'}: add a setup block for it>",
            "tags": ["learned", r["language"] or "te"],
            "say": key,
            "expect": expectation(dict(r)),
            "from": r["created_at"].date().isoformat(),
        })
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write("# Draft replay cases from owners' answers to confirmations. Review, give each a business the\n"
                 "# harness can rebuild, mark it reviewed: true, then run this script with --promote.\n")
        yaml.safe_dump({"cases": cases}, fh, allow_unicode=True, sort_keys=False, width=120)
    print(f"{len(cases)} draft case(s) written to {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
