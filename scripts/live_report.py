"""What one business's live voice conversations added up to. Free: it only reads the log.

    python scripts/live_report.py +919812345678              by the owner's phone number
    python scripts/live_report.py <seller id> --since 2026-12-01

It answers the questions a demo or a pilot is judged on: how many spoken turns ended in a saved
entry, how many needed a touch, how fast the first word of each reply came, how often the
speaker was sent to the owner, and what a completed entry cost. Cost is shown only if the live
model's rates were set (LIVE_PRICE_IN_USD_PER_MTOK, LIVE_PRICE_OUT_USD_PER_MTOK) when the turns ran.
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TURNS = """
select m.id, m.occurred_at, r.payload as reply
  from events m join events r on r.parent_event_id = m.id and r.kind = 'reply_out'
 where m.seller_id = $1 and m.channel = 'live' and m.kind = 'message_in' and m.occurred_at >= $2
 order by m.occurred_at"""
CALLS = """
select c.parent_event_id as turn, res.payload->>'tool' as tool, res.payload->>'status' as status,
       res.payload->'result'->>'tool' as held_tool
  from events c join events res on res.parent_event_id = c.id and res.kind = 'tool_result'
 where c.seller_id = $1 and c.channel = 'live' and c.kind = 'tool_call' and c.occurred_at >= $2"""
# A yes given by a tap goes through the app, not the live channel: counted to tell voice from touch.
TAPS = """
select count(*) from events c join events res on res.parent_event_id = c.id and res.kind = 'tool_result'
 where c.seller_id = $1 and c.channel <> 'live' and c.kind = 'tool_call' and c.occurred_at >= $2
   and res.payload->>'tool' = 'confirm' and res.payload->>'status' = 'done'"""


def percentile(values: list[int], share: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))]


async def summarise(conn: Any, seller_id: str, since: datetime) -> dict[str, Any]:
    turns = await conn.fetch(TURNS, seller_id, since)
    calls = await conn.fetch(CALLS, seller_id, since)
    taps = await conn.fetchval(TAPS, seller_id, since)
    by_turn: dict[Any, list[Any]] = {}
    for call in calls:
        by_turn.setdefault(call["turn"], []).append(call)
    first, device, cost, tokens_in, tokens_out, priced = [], [], 0.0, 0, 0, False
    saved_turns = asked = said_yes = to_owner = refused = cut = flagged = entries = 0
    for turn in turns:
        reply = turn["reply"] or {}
        timing, usage = reply.get("timing") or {}, reply.get("live_usage") or {}
        # Speech is timed on the owner's device (voice_ms). The server's own figure is right only
        # for a typed line: the transcript of speech arrives late, so for speech it reads near zero.
        if timing.get("voice_ms") is not None:
            device.append(int(timing["voice_ms"]))
        elif timing.get("first_audio_ms") is not None:
            first.append(int(timing["first_audio_ms"]))
        cost += float(usage.get("cost_inr") or 0)
        tokens_in += int(usage.get("tokens_in") or 0)
        tokens_out += int(usage.get("tokens_out") or 0)
        priced = priced or bool(usage.get("priced"))
        cut += bool(reply.get("interrupted"))
        flagged += bool((reply.get("guard") or {}).get("invented_amounts"))
        made = [c for c in by_turn.get(turn["id"], []) if c["status"] == "done"]
        entries += len(made)
        saved_turns += bool(made)
        said_yes += sum(1 for c in made if c["tool"] == "confirm")
        asked += sum(1 for c in by_turn.get(turn["id"], []) if c["status"] == "needs_confirmation")
        to_owner += sum(1 for c in by_turn.get(turn["id"], []) if c["status"] == "waiting_for_owner")
        refused += sum(1 for c in by_turn.get(turn["id"], []) if c["status"] == "not_allowed" and c["tool"] != "hold_for_owner")
    return {
        "turns": len(turns), "turns_that_saved": saved_turns, "entries_saved_by_voice": entries,
        "questions_asked": asked, "answered_by_voice": said_yes, "answered_by_tap": int(taps or 0),
        "sent_to_owner": to_owner, "refused": refused, "interruptions": cut, "amounts_flagged": flagged,
        "first_word_ms": {"median": int(statistics.median(device or first)) if (device or first) else None,
                          "p90": percentile(device or first, 0.9), "measured_turns": len(device or first),
                          "on_device": bool(device)},
        "tokens_in": tokens_in, "tokens_out": tokens_out, "priced": priced, "cost_inr": round(cost, 2),
        "cost_per_entry_inr": round(cost / entries, 2) if priced and entries else None,
    }


def show(found: dict[str, Any]) -> str:
    speed = found["first_word_ms"]
    answered = found["answered_by_voice"] + found["answered_by_tap"]
    lines = [
        f"Spoken turns                     {found['turns']}",
        f"  ended in a saved entry         {found['turns_that_saved']}",
        f"Entries saved by voice           {found['entries_saved_by_voice']}",
        f"Read back and asked first        {found['questions_asked']}",
        f"  yes given by voice             {found['answered_by_voice']}" + (
            f"  ({100 * found['answered_by_voice'] // answered}% without a touch)" if answered else ""),
        f"  yes given by a tap             {found['answered_by_tap']}",
        f"Sent to the owner for a yes      {found['sent_to_owner']}",
        f"Refused                          {found['refused']}",
        f"Interruptions                    {found['interruptions']}",
        f"Spoken amounts flagged           {found['amounts_flagged']}",
        "Time to the first word           " + (
            f"median {speed['median'] / 1000:.1f} s, 9 in 10 within {speed['p90'] / 1000:.1f} s ({speed['measured_turns']} turns, "
            + ("timed on the owner's device)" if speed["on_device"] else "timed on the server: not a figure for speech)")
            if speed["median"] is not None else "not measured"),
        f"Tokens in / out                  {found['tokens_in']:,} / {found['tokens_out']:,}",
        "Cost                             " + (
            f"₹{found['cost_inr']:.2f}" + (f", ₹{found['cost_per_entry_inr']:.2f} per saved entry"
                                            if found["cost_per_entry_inr"] is not None else "")
            if found["priced"] else "not priced: set the live model's rates before the turns run"),
    ]
    return "\n".join(lines)


async def main(who: str, since: str | None) -> int:
    from mcp_server.state import AppState

    app = await AppState.create()
    try:
        async with app.db.admin_tx() as conn:
            seller = await conn.fetchrow(
                "select id, business_name, display_name from sellers where id::text = $1 or phone = $1", who)
        if seller is None:
            print(f"No business matches {who}.")
            return 2
        start = datetime.fromisoformat(since).astimezone() if since else datetime(2000, 1, 1, tzinfo=timezone.utc)
        async with app.db.seller_tx(seller["id"]) as conn:
            found = await summarise(conn, seller["id"], start)
        print(f"{seller['business_name'] or seller['display_name']}: live voice" + (f" since {since}" if since else ""))
        print(show(found))
        return 0
    finally:
        await app.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sum up one business's live voice conversations.")
    parser.add_argument("who", help="the owner's phone number, or the business id")
    parser.add_argument("--since", help="only turns from this day on, as 2026-12-01")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.who, args.since)))
