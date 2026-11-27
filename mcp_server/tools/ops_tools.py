"""Operations tools, visible only to the trusted service identity (our own channels).

turn_begin / turn_end        bracket one owner message: log it, assemble context, account for cost
inspect_*                    what the memory graph page and the trace view read
jobs_* / reminder_deliver    the scheduler's side of reminders
episode_build                the day's summary, the time axis of the graph
sellers / tokens             onboarding and access for other MCP clients
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from .. import embeddings
from ..memory import add_usage, build_context, graph_snapshot, node_detail, recent_turns, turn_trace
from ..registry import Identity, SellerCtx, ToolProblem, tool
from ..timeparse import human
from ..util import fold, inr, jsonable, looks_like_id, sid
from .time_tools import next_occurrence, queue_reminder

# ---------------------------------------------------------------------------
# Turn bookkeeping
# ---------------------------------------------------------------------------


class TurnBeginArgs(BaseModel):
    text: str = Field(description="What the owner said, as text.")
    media_ref: str | None = None
    stt: dict[str, Any] | None = Field(None, description="Speech-to-text details when the message was audio.")
    source: str | None = Field(None, description="'photo' when the text includes what was read from a photo. "
                                                 "Anything saved from such a turn is checked with the owner first.")


def _budget(usage: dict[str, Any] | None, limit: float) -> dict[str, Any]:
    used = float(usage["cost_inr"]) if usage else 0.0
    limit = float(usage["budget_inr"]) if usage and usage["budget_inr"] is not None else limit
    return {"used_inr": round(used, 2), "limit_inr": limit, "exceeded": used >= limit > 0,
            "warning": used >= 0.8 * limit > 0}


@tool("turn_begin", model=TurnBeginArgs, scope="ops", kind="control", log=False,
      description="Channel use: log an incoming owner message and return the context for answering it.")
async def turn_begin(sc: SellerCtx, a: TurnBeginArgs) -> dict[str, Any]:
    c, settings = sc.conn, sc.app.settings
    turn_id = await c.fetchval(
        "insert into events (seller_id, channel, kind, actor, thread_key, payload, media_ref)"
        " values ($1, $2, 'message_in', 'owner', $3, $4, $5) returning id",
        sc.seller_id, sc.channel, sc.thread_key, {"text": a.text, "stt": a.stt, "source": a.source}, a.media_ref)
    stt_seconds = float((a.stt or {}).get("seconds") or 0)
    usage = await add_usage(
        c, sc.seller_id, budget_inr=settings.budget_inr, stt_seconds=stt_seconds,
        cost_inr=stt_seconds / 3600 * settings.stt_inr_per_hour)
    context = await build_context(sc, a.text)

    # A confirmed phrase the owner used again has earned a little more trust.
    folded = fold(a.text)
    for row in await c.fetch("select id, phrase from vocabulary where confirmed"):
        if fold(row["phrase"]) and fold(row["phrase"]) in folded:
            await c.execute(
                "update vocabulary set hit_count = hit_count + 1, last_used_at = now() where id = $1", row["id"])

    await c.execute(
        "insert into events (seller_id, channel, kind, actor, thread_key, parent_event_id, payload)"
        " values ($1, $2, 'context', 'system', $3, $4, $5)",
        sc.seller_id, sc.channel, sc.thread_key, turn_id,
        {"mentions": context["mentions"], "semantic": context["semantic"], "stats": jsonable(context["stats"]),
         "text": context["text"]})
    mentioned = [m["id"] for m in context["mentions"]]
    if mentioned:
        await c.execute(
            "insert into event_entities (seller_id, event_id, entity_id, role)"
            " select $1, $2, e.id, 'mentioned' from entities e where e.id = any($3::uuid[]) on conflict do nothing",
            sc.seller_id, turn_id, mentioned)
    return {"status": "ok", "turn_id": str(turn_id), "context": context["text"], "mentions": context["mentions"],
            "semantic": context["semantic"], "stats": context["stats"], "questions": context["questions"],
            "writes_like": context["writes_like"],
            "budget": _budget(usage, settings.budget_inr), "language": sc.seller["primary_language"],
            "business": sc.seller["business_name"] or sc.seller["display_name"]}


class TurnEndArgs(BaseModel):
    turn_id: str
    reply: str
    model: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = Field(0, description="How much of tokens_in the provider read from its cache.")
    ms: int = 0
    tts_chars: int = 0
    meta: dict[str, Any] = Field(default_factory=dict, description="Anything else worth keeping about the reply.")


@tool("turn_end", model=TurnEndArgs, scope="ops", kind="control", log=False,
      description="Channel use: log the assistant's reply, keep the thread buffer, and account for cost.")
async def turn_end(sc: SellerCtx, a: TurnEndArgs) -> dict[str, Any]:
    c, s = sc.conn, sc.app.settings
    owner_text = await c.fetchval(
        "select payload->>'text' from events where id = $1 and kind = 'message_in'", a.turn_id)
    if owner_text is None:
        raise ToolProblem("not_found", "No such turn.")
    cost = s.chat_cost_usd(a.tokens_in, a.tokens_out, a.tokens_cached) * s.usd_inr
    embed_chars, sc.app.embedder.chars_embedded = sc.app.embedder.chars_embedded, 0
    cost += embed_chars / 4 * s.price_embed_usd_per_mtok / 1_000_000 * s.usd_inr
    cost += a.tts_chars / 10_000 * s.tts_inr_per_10k_chars
    await c.execute(
        "insert into events (seller_id, channel, kind, actor, thread_key, parent_event_id, payload, model,"
        " tokens_in, tokens_out, cost_inr) values ($1, $2, 'reply_out', 'assistant', $3, $4, $5, $6, $7, $8, $9)",
        sc.seller_id, sc.channel, sc.thread_key, a.turn_id, {"text": a.reply, "ms": a.ms, **a.meta}, a.model,
        a.tokens_in, a.tokens_out, round(cost, 4))
    await c.executemany(
        "insert into thread_turns (seller_id, thread_key, role, text, event_id) values ($1, $2, $3, $4, $5)",
        [(sc.seller_id, sc.thread_key, "owner", owner_text, a.turn_id),
         (sc.seller_id, sc.thread_key, "assistant", a.reply, a.turn_id)])
    usage = await add_usage(c, sc.seller_id, budget_inr=s.budget_inr, turns=1, tokens_in=a.tokens_in,
                            tokens_out=a.tokens_out, cost_inr=cost)
    return {"status": "ok", "cost_inr": round(cost, 4), "month": jsonable(usage), "budget": _budget(usage, s.budget_inr)}


class Empty(BaseModel):
    pass


@tool("warm_up", model=Empty, scope="ops", kind="control", needs_seller=False, log=False,
      description="Channel use: the owner is about to send something. Open the connection to the embedding "
                  "model now, so the message itself does not wait for a handshake and a fresh access token.")
async def warm_up(app: Any, identity: Identity, a: Empty) -> dict[str, Any]:
    task = asyncio.ensure_future(app.embedder.embed("warm", timeout=6.0))
    app.background.add(task)
    task.add_done_callback(app.background.discard)
    return {"status": "ok", "embeddings": app.embedder.enabled}


class UsageArgs(BaseModel):
    tts_chars: int = Field(0, ge=0)
    stt_seconds: float = Field(0, ge=0)
    tokens_in: int = Field(0, ge=0, description="A model call made outside a turn's own loop.")
    tokens_out: int = Field(0, ge=0)
    searches: int = Field(0, ge=0, description="Web lookups, which are billed per request.")


@tool("usage_add", model=UsageArgs, scope="ops", kind="control", log=False,
      description="Channel use: meter work that happened outside a turn's own loop: reading a reply aloud, "
                  "a second look at a message, a web lookup.")
async def usage_add(sc: SellerCtx, a: UsageArgs) -> dict[str, Any]:
    s = sc.app.settings
    cost = a.tts_chars / 10_000 * s.tts_inr_per_10k_chars + a.stt_seconds / 3600 * s.stt_inr_per_hour
    cost += (a.tokens_in * s.price_in_usd_per_mtok + a.tokens_out * s.price_out_usd_per_mtok) / 1_000_000 * s.usd_inr
    cost += a.searches * s.price_search_usd_per_1k / 1000 * s.usd_inr
    usage = await add_usage(sc.conn, sc.seller_id, budget_inr=s.budget_inr, stt_seconds=a.stt_seconds,
                            tokens_in=a.tokens_in, tokens_out=a.tokens_out, cost_inr=cost)
    return {"status": "ok", "cost_inr": round(cost, 4), "budget": _budget(usage, s.budget_inr)}


# ---------------------------------------------------------------------------
# Inspection: the memory graph page
# ---------------------------------------------------------------------------


@tool("inspect_graph", model=Empty, scope="ops", kind="read", log=False,
      description="Console use: the whole business graph with operational satellites and layer counts.")
async def inspect_graph(sc: SellerCtx, a: Empty) -> dict[str, Any]:
    snapshot = await graph_snapshot(sc)
    usage = await sc.conn.fetchrow(
        "select turns, tokens_in, tokens_out, stt_seconds, cost_inr, budget_inr from usage_monthly"
        " where month = date_trunc('month', now())::date")
    snapshot["usage"] = jsonable(dict(usage)) if usage else None
    snapshot["business"] = {"name": sc.seller["business_name"], "owner": sc.seller["display_name"],
                            "language": sc.seller["primary_language"], "timezone": sc.seller["timezone"]}
    return {"status": "ok", **snapshot}


class NodeArgs(BaseModel):
    id: str


@tool("inspect_node", model=NodeArgs, scope="ops", kind="read", log=False,
      description="Console use: one node with its facts, links, orders, money, reminders and mentions.")
async def inspect_node(sc: SellerCtx, a: NodeArgs) -> dict[str, Any]:
    detail = await node_detail(sc, a.id)
    if detail is None:
        raise ToolProblem("not_found", "No such node.")
    return {"status": "ok", **detail}


class TurnsArgs(BaseModel):
    limit: int = Field(40, ge=1, le=200)


@tool("inspect_turns", model=TurnsArgs, scope="ops", kind="read", log=False,
      description="Console use: recent owner messages with replies and the nodes each one touched.")
async def inspect_turns(sc: SellerCtx, a: TurnsArgs) -> dict[str, Any]:
    return {"status": "ok", "turns": await recent_turns(sc, a.limit)}


class TurnArgs(BaseModel):
    turn_id: str


@tool("inspect_turn", model=TurnArgs, scope="ops", kind="read", log=False,
      description="Console use: everything that happened inside one turn, step by step.")
async def inspect_turn(sc: SellerCtx, a: TurnArgs) -> dict[str, Any]:
    trace = await turn_trace(sc, a.turn_id)
    if trace is None:
        raise ToolProblem("not_found", "No such turn.")
    return {"status": "ok", **trace}


# ---------------------------------------------------------------------------
# Reminders: scheduler side
# ---------------------------------------------------------------------------


class ClaimArgs(BaseModel):
    limit: int = Field(20, ge=1, le=100)


@tool("jobs_claim_due", model=ClaimArgs, scope="ops", kind="control", needs_seller=False, log=False,
      description="Scheduler use: claim jobs that are due, across all sellers.")
async def jobs_claim_due(app: Any, identity: Identity, a: ClaimArgs) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        await conn.execute(
            "update scheduled_jobs set status = 'queued' where status = 'running'"
            " and locked_at < now() - interval '10 minutes'")
        rows = await conn.fetch(
            "update scheduled_jobs set status = 'running', locked_at = now(), attempts = attempts + 1"
            " where id in (select id from scheduled_jobs where status = 'queued' and run_at <= now()"
            "              order by run_at limit $1 for update skip locked)"
            " returning id, seller_id, job_type, commitment_id", a.limit)
    return {"status": "ok", "jobs": [jsonable(dict(r)) for r in rows]}


REMINDER_WORDS = {
    "te": ("Gurthu chestunnanu", "Aipoyindi", "Repu gurthu chey"),
    "hi": ("Yaad dila raha hoon", "Ho gaya", "Kal yaad dilana"),
    "en": ("Reminder", "Done", "Remind me tomorrow"),
}


class DeliverArgs(BaseModel):
    job_id: str


@tool("reminder_deliver", model=DeliverArgs, scope="ops", kind="control", log=False,
      description="Scheduler use: turn a due reminder job into the message the channel should send.")
async def reminder_deliver(sc: SellerCtx, a: DeliverArgs) -> dict[str, Any]:
    c = sc.conn
    job = await c.fetchrow("select id, commitment_id, status from scheduled_jobs where id = $1", a.job_id)
    if job is None:
        raise ToolProblem("not_found", "No such job.")
    cm = await c.fetchrow(
        "select cm.id, cm.kind, cm.title, cm.details, cm.status, cm.remind_at, cm.recurrence, cm.about_entity_id,"
        " e.name as about_name from commitments cm left join entities e on e.id = cm.about_entity_id"
        " where cm.id = $1", job["commitment_id"])
    if cm is None or cm["status"] not in ("open", "snoozed"):
        await c.execute("update scheduled_jobs set status = 'cancelled' where id = $1", a.job_id)
        return {"status": "ok", "sent": False, "reason": "the reminder is no longer open"}

    lead, done_label, snooze_label = REMINDER_WORDS.get(sc.seller["primary_language"][:2], REMINDER_WORDS["en"])
    text = f"{lead}: {cm['title']}"
    pending = None
    if cm["about_entity_id"]:
        # The amount is read now, at send time, not copied from when the reminder was made.
        pending = await c.fetchval(
            "select coalesce(sum(balance_inr), 0) from order_balances where customer_entity_id = $1"
            " and balance_inr > 0", cm["about_entity_id"])
        if pending and pending > 0:
            orders = await c.fetch(
                "select o.order_no from order_balances b join orders o on o.id = b.order_id"
                " where b.customer_entity_id = $1 and b.balance_inr > 0 order by o.placed_at limit 4",
                cm["about_entity_id"])
            text += f". {cm['about_name']}: {inr(pending)} pending (order " + \
                    ", ".join(f"#{o['order_no']}" for o in orders) + ")"
        elif cm["details"] and cm["kind"] != "collect":
            text += f". {cm['details']}"
    elif cm["details"]:
        text += f". {cm['details']}"

    event_id = await c.fetchval(
        "insert into events (seller_id, channel, kind, actor, thread_key, payload) values"
        " ($1, $2, 'reminder_sent', 'assistant', $3, $4) returning id",
        sc.seller_id, sc.channel, sc.thread_key,
        {"text": text, "commitment_id": str(cm["id"]), "commitment": sid(cm["id"]), "kind": cm["kind"],
         "about": cm["about_name"], "pending_inr": jsonable(pending),
         "buttons": [{"id": "done", "label": done_label}, {"id": "snooze", "label": snooze_label}]})
    await c.execute("update scheduled_jobs set status = 'done' where id = $1", a.job_id)
    if cm["about_entity_id"]:
        await c.execute(
            "insert into event_entities (seller_id, event_id, entity_id, role) values ($1, $2, $3, 'subject')"
            " on conflict do nothing", sc.seller_id, event_id, cm["about_entity_id"])
    if cm["recurrence"] and cm["remind_at"]:
        upcoming = next_occurrence(cm["remind_at"], cm["recurrence"])
        while upcoming and upcoming <= sc.now:
            upcoming = next_occurrence(upcoming, cm["recurrence"])
        if upcoming:
            await c.execute("update commitments set remind_at = $2, due_at = $2 where id = $1", cm["id"], upcoming)
            await queue_reminder(sc, cm["id"], upcoming)
    return {"status": "ok", "sent": True, "event_id": str(event_id), "text": text, "commitment": sid(cm["id"]),
            "buttons": [{"id": "done", "label": done_label}, {"id": "snooze", "label": snooze_label}]}


class PollArgs(BaseModel):
    after: str | None = Field(None, description="ISO time; only notifications after it.")


@tool("notifications_poll", model=PollArgs, scope="ops", kind="read", log=False,
      description="Channel use: reminders sent to the owner since a given time.")
async def notifications_poll(sc: SellerCtx, a: PollArgs) -> dict[str, Any]:
    after = datetime.fromisoformat(a.after) if a.after else sc.now - timedelta(hours=12)
    rows = await sc.conn.fetch(
        "select id, kind, occurred_at, payload from events where kind in ('reminder_sent', 'brief_sent', 'order_request', 'payment_claim', 'order_nudge')"
        " and payload->>'text' is not null and occurred_at > $1 order by occurred_at limit 30", after)
    return {"status": "ok", "notifications": [
        {"id": str(r["id"]), "type": r["kind"], "at": jsonable(r["occurred_at"]), **r["payload"]} for r in rows]}


# ---------------------------------------------------------------------------
# Episodes: the time axis
# ---------------------------------------------------------------------------


class EpisodeArgs(BaseModel):
    day: str | None = Field(None, description="ISO date. Default today, in the seller's timezone.")


@tool("episode_build", model=EpisodeArgs, scope="ops", kind="control", log=False,
      description="Summarise one day of conversation and actions into an episode, and embed it.")
async def episode_build(sc: SellerCtx, a: EpisodeArgs) -> dict[str, Any]:
    c = sc.conn
    tz = sc.now.tzinfo
    day = datetime.fromisoformat(a.day).date() if a.day else sc.now.date()
    start = datetime.combine(day, time(0, 0), tz)
    end = start + timedelta(days=1)
    turns = await c.fetch(
        "select t.id, t.occurred_at, t.payload->>'text' as said,"
        " (select r.payload->>'text' from events r where r.parent_event_id = t.id and r.kind = 'reply_out'"
        "   order by r.occurred_at desc limit 1) as reply"
        " from events t where t.kind = 'message_in' and t.occurred_at >= $1 and t.occurred_at < $2"
        " order by t.occurred_at", start, end)
    # What happened on the shop page is part of the day even when nobody spoke to the assistant.
    on_page = [r["text"] for r in await c.fetch(
        "select payload->>'text' as text from events where kind in ('order_request', 'payment_claim')"
        " and occurred_at >= $1 and occurred_at < $2 order by occurred_at", start, end)]
    if not turns and not on_page:
        return {"status": "ok", "built": False, "reason": "nothing happened that day"}
    done = await c.fetch(
        "select r.payload->'result'->>'summary' as summary from events r join events k on k.id = r.parent_event_id"
        " where r.kind = 'tool_result' and r.payload->>'status' = 'done' and k.occurred_at >= $1"
        " and k.occurred_at < $2 and r.payload->'result'->>'summary' is not null order by r.occurred_at", start, end)
    entity_ids = [r["entity_id"] for r in await c.fetch(
        "select distinct ee.entity_id from event_entities ee join events ev on ev.id = ee.event_id"
        " where ev.occurred_at >= $1 and ev.occurred_at < $2", start, end)]
    actions = [d["summary"] for d in done]
    transcript = "\n".join(f"owner: {t['said']}\nassistant: {t['reply'] or ''}" for t in turns)[:9000]
    summary, tokens = None, (0, 0)
    if sc.app.chat is not None:
        from google.genai import types

        prompt = (
            "You keep the long-term memory of a small Indian business owner's assistant.\n"
            f"Summarise {day:%A %d %B %Y} in 3 to 5 short, plain English sentences for future recall. "
            "State facts only: orders taken and for whom, money received or paid, promises and reminders "
            "made, new people or products, anything left unresolved. Use names. No preamble.\n\n"
            "THINGS THAT WERE SAVED:\n" + ("\n".join(f"- {x}" for x in actions) or "- nothing") +
            ("\n\nON THE SHOP PAGE:\n" + "\n".join(f"- {x}" for x in on_page[:12]) if on_page else "") +
            "\n\nCONVERSATION:\n" + transcript)
        try:
            response = await sc.app.chat.aio.models.generate_content(
                model=sc.app.settings.gemini_model, contents=prompt,
                config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=500))
            summary = (response.text or "").strip() or None
            usage = response.usage_metadata
            tokens = (usage.prompt_token_count or 0, (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0))
        except Exception as e:  # noqa: BLE001
            summary = None
            reason = f"{type(e).__name__}: {str(e)[:120]}"
    if summary is None:
        summary = (f"{len(turns)} messages. " + ("Saved: " + "; ".join(actions[:8]) if actions else "Nothing was saved.")
                   + (f" On the shop page: {'; '.join(x.split('. Open')[0] for x in on_page[:4])}." if on_page else ""))
    await c.execute("delete from episodes where period_start = $1", start)
    episode_id = await c.fetchval(
        "insert into episodes (seller_id, period_start, period_end, summary, highlights, entity_ids)"
        " values ($1, $2, $3, $4, $5, $6) returning id",
        sc.seller_id, start, end, summary,
        [{"type": "saved", "text": x} for x in actions[:20]] + [{"type": "page", "text": x} for x in on_page[:10]], entity_ids)
    s = sc.app.settings
    cost = (tokens[0] * s.price_in_usd_per_mtok + tokens[1] * s.price_out_usd_per_mtok) / 1_000_000 * s.usd_inr
    await add_usage(c, sc.seller_id, budget_inr=s.budget_inr, tokens_in=tokens[0], tokens_out=tokens[1], cost_inr=cost)
    app, seller_id = sc.app, sc.seller_id
    sc.after_commit.append(lambda: embeddings.embed_episode(app, seller_id, str(episode_id)))
    return {"status": "ok", "built": True, "day": day.isoformat(), "summary": summary, "turns": len(turns),
            "nodes": len(entity_ids)}


# ---------------------------------------------------------------------------
# Maintenance, sellers, tokens (not bound to one seller)
# ---------------------------------------------------------------------------


@tool("maintenance_tick", model=Empty, scope="ops", kind="control", needs_seller=False, log=False,
      description="Scheduler use: purge expired rows, fill in missing embeddings, build the day's episodes.")
async def maintenance_tick(app: Any, identity: Identity, a: Empty) -> dict[str, Any]:
    from ..registry import dispatch

    async with app.db.admin_tx() as conn:
        await conn.execute("select app.purge_expired()")
        await conn.execute("delete from files where expires_at is not null and expires_at < now()")   # week-old exports
        sellers = await conn.fetch(
            "select s.id, s.timezone, (select max(period_start) from episodes ep where ep.seller_id = s.id) as last_episode,"
            " (select max(occurred_at) from events ev where ev.seller_id = s.id and ev.kind = 'message_in') as last_turn"
            " from sellers s")
    embedded, episodes, linked = 0, 0, 0
    for s in sellers:
        # People saved before they were linked to the business get the plain link now.
        async with app.db.seller_tx(s["id"]) as conn:
            status = await conn.execute(
                "insert into edges (seller_id, from_entity_id, relation, to_entity_id)"
                " select e.seller_id, e.id, 'known_to', b.business_entity_id from entities e"
                " join sellers b on b.id = e.seller_id where e.kind = 'person' and e.status = 'active'"
                " and b.business_entity_id is not null and not exists (select 1 from edges x where x.valid_to is null"
                "   and ((x.from_entity_id = e.id and x.to_entity_id = b.business_entity_id)"
                "     or (x.from_entity_id = b.business_entity_id and x.to_entity_id = e.id)))")
            linked += int(status.split()[-1])
        counts = await embeddings.backfill(app, s["id"])
        embedded += sum(counts.values())
        now = datetime.now(ZoneInfo(s["timezone"] or "Asia/Kolkata"))
        today = datetime.combine(now.date(), time(0, 0), now.tzinfo)
        spoke_today = s["last_turn"] is not None and s["last_turn"] >= today
        has_today = s["last_episode"] is not None and s["last_episode"] >= today
        if spoke_today and not has_today and now.hour >= 22:
            result = await dispatch(app, identity, "episode_build", {}, {"seller_id": str(s["id"]), "channel": "scheduler"})
            episodes += 1 if result.get("built") else 0
    return {"status": "ok", "sellers": len(sellers), "embedded": embedded, "episodes_built": episodes,
            "people_linked": linked}


@tool("speech_terms", model=Empty, scope="ops", kind="read", log=False,
      description="Channel use: the names the speech recogniser should listen for: this owner's business, "
                  "products, people and places, and the words they have confirmed.")
async def speech_terms(sc: SellerCtx, a: Empty) -> dict[str, Any]:
    from ..learning import is_kin_word
    rows = await sc.conn.fetch(
        "select e.id, e.kind, e.name, e.aliases, coalesce(i.active, false) as is_item,"
        " (select max(occurred_at) from events ev where ev.payload->'mentions' ? e.id::text) as last_said"
        " from entities e left join items i on i.entity_id = e.id where e.status = 'active'")
    words = await sc.conn.fetch(
        "select phrase from vocabulary where confirmed and target_kind <> 'not_entity' order by hit_count desc limit 20")
    rank = {"business": 0, "item": 1, "person": 2, "place": 3}
    ordered = sorted(
        (dict(r) for r in rows),
        key=lambda r: (rank.get("item" if r["is_item"] else r["kind"], 4),
                       -(r["last_said"].timestamp() if r["last_said"] else 0)))
    terms: list[str] = []
    seen: set[str] = set()

    def keep(text: str | None) -> None:
        text = (text or "").strip()
        if len(text) < 3 or len(text) > 64 or looks_like_id(text) or is_kin_word(text) or fold(text) in seen:
            return
        seen.add(fold(text))
        terms.append(text)

    for r in ordered:
        keep(r["name"])
    for r in ordered:
        for alias in r["aliases"] or []:
            keep(alias)
    for w in words:
        keep(w["phrase"])
    return {"status": "ok", "terms": terms[:50]}


@tool("sellers_list", model=Empty, scope="ops", kind="read", needs_seller=False, log=False,
      description="Console use: the businesses on this server.")
async def sellers_list(app: Any, identity: Identity, a: Empty) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select s.id, s.phone, s.display_name, s.business_name, s.primary_language, s.created_at,"
            " (select count(*) from entities e where e.seller_id = s.id and e.status = 'active') as nodes,"
            " (select count(*) from events ev where ev.seller_id = s.id and ev.kind = 'message_in') as turns"
            " from sellers s order by s.created_at")
    return {"status": "ok", "sellers": [jsonable(dict(r)) for r in rows]}


class PhoneArgs(BaseModel):
    phone: str = Field(description="The sender's number in any spelling: +91 98765 43210, 919876543210.")


@tool("seller_by_phone", model=PhoneArgs, scope="ops", kind="read", needs_seller=False, log=False,
      description="Channel use: which business, if any, belongs to the owner writing from this phone number.")
async def seller_by_phone(app: Any, identity: Identity, a: PhoneArgs) -> dict[str, Any]:
    digits = "".join(ch for ch in a.phone if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    if len(digits) < 8:
        return {"status": "not_found"}
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select id, display_name, business_name, primary_language from sellers"
            " where regexp_replace(phone, '[^0-9]', '', 'g') = $1", digits)
    if len(rows) != 1:      # nobody, or the same number on two businesses: never guess whose message it is
        return {"status": "not_found"}
    return {"status": "ok", "seller": jsonable(dict(rows[0]))}


class TelegramChatArgs(BaseModel):
    chat_id: int = Field(description="The owner's private Telegram chat id.")


class TelegramLinkArgs(TelegramChatArgs):
    phone: str = Field(description="The number the owner shared from their own Telegram account.")


@tool("seller_by_telegram", model=TelegramChatArgs, scope="ops", kind="read", needs_seller=False, log=False,
      description="Channel use: which business, if any, this Telegram chat has been linked to.")
async def seller_by_telegram(app: Any, identity: Identity, a: TelegramChatArgs) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        row = await conn.fetchrow("select id, display_name, business_name, primary_language from sellers"
                                  " where telegram_chat_id = $1", a.chat_id)
    return {"status": "ok", "seller": jsonable(dict(row))} if row else {"status": "not_found"}


@tool("telegram_link", model=TelegramLinkArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Channel use: tie a Telegram chat to the business whose owner's number it shared. The channel "
                  "checks that the number is the sender's own before calling this.")
async def telegram_link(app: Any, identity: Identity, a: TelegramLinkArgs) -> dict[str, Any]:
    found = await seller_by_phone(app, identity, PhoneArgs(phone=a.phone))
    if found["status"] != "ok":
        return {"status": "not_found"}
    async with app.db.admin_tx() as conn:
        # One chat, one business: a chat linked before to another business is moved, never shared.
        await conn.execute("update sellers set telegram_chat_id = null, telegram_linked_at = null"
                           " where telegram_chat_id = $1 and id <> $2", a.chat_id, found["seller"]["id"])
        await conn.execute("update sellers set telegram_chat_id = $1, telegram_linked_at = now() where id = $2",
                           a.chat_id, found["seller"]["id"])
    return {"status": "done", "seller": found["seller"]}


@tool("telegram_unlink", model=TelegramChatArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Channel use: the owner asked to disconnect this Telegram chat.")
async def telegram_unlink(app: Any, identity: Identity, a: TelegramChatArgs) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        gone = await conn.fetchval("update sellers set telegram_chat_id = null, telegram_linked_at = null"
                                   " where telegram_chat_id = $1 returning id", a.chat_id)
    return {"status": "done" if gone else "not_found"}


@tool("owner_reach", model=Empty, scope="ops", kind="read", log=False,
      description="Channel use: how to reach this owner. Their number, their language, and when they last "
                  "wrote on WhatsApp, which decides what WhatsApp allows the business to send them.")
async def owner_reach(sc: SellerCtx, a: Empty) -> dict[str, Any]:
    last = await sc.conn.fetchval(
        "select max(occurred_at) from events where kind = 'message_in' and channel = 'whatsapp'")
    digits = "".join(ch for ch in sc.seller["phone"] or "" if ch.isdigit())
    chat = await sc.conn.fetchval("select telegram_chat_id from sellers where id = $1", sc.seller_id)
    return {"status": "ok", "phone": digits or None, "language": sc.seller["primary_language"],
            "telegram_chat_id": chat,
            "whatsapp_last_in": jsonable(last),
            "whatsapp_window_open": bool(last and sc.now - last.astimezone(sc.now.tzinfo) < timedelta(hours=24))}


class SellerCreateArgs(BaseModel):
    phone: str = Field(description="The owner's WhatsApp number.")
    display_name: str = Field(description="The owner's name.")
    business_name: str
    language: str = Field("te", description="te, hi or en.")
    interview: bool = Field(False, description="True for a real new owner: the assistant leads their first "
                                               "conversation to get to know the business.")


@tool("seller_create", model=SellerCreateArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Console use: add a business. Creates the seller and its business node.")
async def seller_create(app: Any, identity: Identity, a: SellerCreateArgs) -> dict[str, Any]:
    from .memory_tools import norm_phone

    phone = norm_phone(a.phone) or a.phone.strip()
    async with app.db.admin_tx() as conn:
        if await conn.fetchval("select 1 from sellers where phone = $1", phone):
            raise ToolProblem("invalid", "A business with that phone number already exists.")
        seller_id = await conn.fetchval(
            "select app.create_seller($1, $2, $3, $4)", phone, a.display_name.strip(), a.business_name.strip(),
            (a.language or "te").strip().lower()[:5])
        if not a.interview:
            await conn.execute("update sellers set onboarded_at = now() where id = $1", seller_id)
    return {"status": "done", "seller_id": str(seller_id), "business_name": a.business_name.strip()}


class TokenArgs(BaseModel):
    seller_id: str
    label: str = "mcp client"


@tool("token_issue", model=TokenArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Console use: issue an access token bound to one seller, for another MCP client to connect with.")
async def token_issue(app: Any, identity: Identity, a: TokenArgs) -> dict[str, Any]:
    token = "brn_" + secrets.token_urlsafe(32)
    async with app.db.admin_tx() as conn:
        if not await conn.fetchval("select 1 from sellers where id = $1", a.seller_id):
            raise ToolProblem("not_found", "No such seller.")
        await conn.execute(
            "insert into api_tokens (seller_id, token_hash, label) values ($1, $2, $3)",
            a.seller_id, hashlib.sha256(token.encode()).hexdigest(), a.label)
    return {"status": "done", "token": token, "note": "Shown once. Only its hash is stored."}
