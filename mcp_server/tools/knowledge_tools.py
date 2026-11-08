"""Current outside knowledge: one tool that looks something up on the web.

The assistant's own knowledge is fine for advice, and stale for anything that changes: a
market price, this year's festival date, a tax limit, a scheme. `look_up` asks Gemini with
Google Search grounding and returns a short answer with its sources.

What goes to a search engine is a question about the world. Code refuses a question that
names one of the owner's people or carries a phone number.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, time as dtime
from typing import Any

from pydantic import BaseModel, Field

from ..memory import add_usage
from ..registry import SellerCtx, ToolProblem, tool
from ..util import best_mention, fold

logger = logging.getLogger("brain")

LOOKUP = """\
You look something up on the web for the assistant of a small business in India, and report what you find.
- At most 6 short lines of plain text. No markdown.
- Give the specific figure, date, name or rule, and say where and when it applies. For a price give a
  range and the place. For a tax or legal rule name the authority and say if it differs by state or by
  kind of business.
- Use the rupee sign for amounts. If sources disagree, or the web does not clearly answer, say so plainly.
- Report only what the sources say. Do not give advice.
"""
# Kinds of node that are fine to name in a search: things and public places, not the owner's people.
PUBLIC_KINDS = {"item", "material", "batch", "business", "place", "shop", "company", "organisation",
                "organization", "brand", "market"}
OFF = "Answer from what you know instead, and say it may not be current."


class LookUpArgs(BaseModel):
    question: str = Field(min_length=8, max_length=400, description=(
        "One self-contained question about the outside world, with the place and the year when they matter: "
        "'GST registration turnover limit for a goods business in Telangana in 2026', 'wholesale price of raw "
        "mango per kg in Hyderabad this week'. Never a customer's name, a phone number or anything from the "
        "owner's records."))


def _plain(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text or "")
    return re.sub(r"(?m)^\s*[*#]+\s*", "", text).strip()


async def keep_private(sc: SellerCtx, question: str, where: str = "a web lookup") -> None:
    """Refuse a question for the outside world that carries a phone number or names one of the owner's people."""
    if re.search(r"\d{10}", re.sub(r"[\s\-()+]", "", question)):
        raise ToolProblem("invalid", f"Leave phone numbers out of {where}. Ask about the world in general terms.")
    words = fold(question).split()
    for e in await sc.directory():
        if e["kind"] in PUBLIC_KINDS or len(fold(e["name"])) < 4:
            continue
        if best_mention([e["name"], *e["aliases"]], words)[0] >= 0.9:
            raise ToolProblem("invalid", f"Leave {e['name']} out of the question. {where.capitalize()} is about the "
                              "world, not about the owner's people. Ask it in general terms.")


async def may_search(sc: SellerCtx, question: str) -> None:
    """Refuse a lookup that is switched off, would leak the owner's people, or is over today's limit."""
    settings = sc.app.settings
    if not settings.web_lookup or sc.app.genai is None:
        raise ToolProblem("invalid", "Web lookup is switched off here. " + OFF)
    await keep_private(sc, question)
    midnight = datetime.combine(sc.now.date(), dtime.min, tzinfo=sc.now.tzinfo)
    used = await sc.conn.fetchval(
        "select count(*) from events where kind = 'tool_result' and payload->>'tool' = 'look_up'"
        " and payload->>'status' = 'ok' and occurred_at >= $1", midnight)
    if used >= settings.web_lookup_daily_limit:
        raise ToolProblem("invalid", "Today's web lookups are used up. " + OFF)


@tool(
    "look_up", model=LookUpArgs, kind="read",
    description="""Look up something current or local on the web: a market price, a festival date, a
    government rule, limit, scheme or deadline, what is in season. Use it when the right answer depends
    on facts that change or that you are not sure of. Then answer from what it returns and say it came
    from a web search. Not for the owner's own records, and not for advice you can give yourself.""",
)
async def look_up(sc: SellerCtx, a: LookUpArgs) -> dict[str, Any]:
    question = " ".join(a.question.split())
    await may_search(sc, question)
    s = sc.app.settings

    from google.genai import types

    try:
        response = await asyncio.wait_for(sc.app.genai.aio.models.generate_content(
            model=s.lookup_model,
            contents=f"Today is {sc.now:%d %B %Y}. The business is in India.\n\n{question}",
            config=types.GenerateContentConfig(
                system_instruction=LOOKUP, tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.0, max_output_tokens=700)), timeout=25)
    except Exception as e:  # noqa: BLE001
        logger.warning("web lookup failed (%s): %s", type(e).__name__, str(e)[:200])
        raise ToolProblem("invalid", "The web lookup did not work just now. " + OFF) from e
    candidate = response.candidates[0] if response.candidates else None
    ground = getattr(candidate, "grounding_metadata", None) if candidate else None
    answer = _plain(response.text or "")
    if not answer:
        raise ToolProblem("invalid", "The web lookup returned nothing. " + OFF)
    sources: list[dict[str, str]] = []
    for chunk in (getattr(ground, "grounding_chunks", None) or []):
        web = getattr(chunk, "web", None)
        if web is not None and web.uri and (web.title or web.uri) not in {x["title"] for x in sources}:
            sources.append({"title": web.title or web.uri, "url": web.uri})
    searched = list(getattr(ground, "web_search_queries", None) or [])[:3]
    entry = getattr(ground, "search_entry_point", None)
    grounded = bool(sources or searched)

    meta = response.usage_metadata
    tokens_in = (meta.prompt_token_count or 0) if meta else 0
    tokens_out = ((meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)) if meta else 0
    cost = (tokens_in * s.price_in_usd_per_mtok + tokens_out * s.price_out_usd_per_mtok) / 1_000_000 * s.usd_inr
    cost += (s.price_search_usd_per_1k / 1000 * s.usd_inr) if grounded else 0
    await add_usage(sc.conn, sc.seller_id, budget_inr=s.budget_inr, tokens_in=tokens_in, tokens_out=tokens_out, cost_inr=cost)

    out: dict[str, Any] = {
        "status": "ok", "answer": answer, "from_the_web": grounded, "as_of": f"{sc.now:%d %b %Y}",
        "sources": [x["title"] for x in sources[:5]],
        "says": "Looked it up on the web." if grounded else "The web gave no sources for this.",
        # For the channel to show, not for the model to read: links, and Google's own search
        # suggestion, which its terms ask to be displayed next to a grounded answer.
        "_display": {"links": sources[:5], "searched": searched, "cost_inr": round(cost, 3),
                     "suggestions_html": getattr(entry, "rendered_content", None) if entry else None},
    }
    if not grounded:
        out["note"] = ("No web source backed this, so treat it as general knowledge: say so, and write ~ before any "
                       "rupee figure from it.")
    return out
