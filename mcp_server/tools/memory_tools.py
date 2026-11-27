"""Graph memory tools: recall, remember_entity, remember_fact, link, remember_vocabulary, forget."""
from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..memory import (MENTION_THRESHOLD, NEUTRAL_RELATION, RELATION_ROLES, ROLE_RELATIONS, details_note, ensure_edge,
                      role_from_relation,
                      entity_cards, find_mentions, give_role, link_to_business, queue_embed, render_card,
                      semantic_hits)
from ..learning import is_kin_word
from ..policy import Plan, applier, planner, submit
from ..refs import describe_candidates, match_entities, pick_entity
from ..registry import SellerCtx, ToolProblem, tool
from ..util import best_mention, fold, sid, spoken_numbers


def conf() -> Any:
    return Field(0.9, ge=0, le=1, description="How sure you are, 0 to 1, that this is exactly what the owner meant.")


ROLE_KINDS = {
    "customer", "client", "buyer", "supplier", "vendor", "helper", "worker", "staff", "employee",
    "friend", "relative", "family", "delivery_boy", "delivery_person", "agent", "owner",
    "tenant", "resident", "guest", "member", "student", "patient", "subscriber",
}


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").strip().lower()).strip("_")


def norm_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        return "+91" + digits
    if len(digits) == 12 and digits.startswith("91"):
        return "+" + digits
    return "+" + digits if digits else None


def parse_value(text: Any) -> Any:
    """Facts arrive as text; keep numbers, booleans and small objects as what they are."""
    if not isinstance(text, str):
        return text
    stripped = text.strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", stripped) or stripped in ("true", "false") or stripped[:1] in "[{":
        try:
            return json.loads(stripped)
        except ValueError:
            return stripped
    return stripped


# ---------------------------------------------------------------------------
# recall
# ---------------------------------------------------------------------------


class RecallArgs(BaseModel):
    query: str = Field(description="A name, a phrase or a question, in any language or script.")
    kinds: list[str] | None = Field(None, description="Only these kinds of node, for example ['person'].")
    limit: int = Field(6, ge=1, le=15)


@tool(
    "recall", model=RecallArgs, kind="read",
    description="""Look up what is remembered about people, products, materials, places or anything else.
    Returns each matching node with its properties, links to other nodes, money pending, open orders,
    last order and reminders, plus related earlier episodes. Use it before answering questions about
    someone, and whenever the details you need are not already in the context.""",
)
async def recall(sc: SellerCtx, a: RecallArgs) -> dict[str, Any]:
    kinds = {norm_key(k) for k in a.kinds} if a.kinds else None
    direct, _ = await match_entities(sc, a.query, kinds=kinds)
    mentions = await find_mentions(sc, a.query, limit=12)
    semantic = await semantic_hits(sc, a.query, k=10)
    ids: list[str] = [str(e["id"]) for e in direct] + [m["id"] for m in mentions if not kinds or m["kind"] in kinds]
    ids += [h["entity_id"] for h in semantic if h["entity_id"]]
    cards = await entity_cards(sc, ids)
    if kinds:
        cards = [c for c in cards if c["kind"] in kinds]
    cards = cards[: a.limit]
    sc.touch(*[c["uid"] for c in cards])
    earlier = [h["content"] for h in semantic if h["source"] == "episode"][:3]
    if not cards and not earlier:
        return {"status": "ok", "found": 0, "memory": "Nothing I remember matches that."}
    out: dict[str, Any] = {"status": "ok", "found": len(cards),
                           "memory": "\n".join(render_card(c, sc.now) for c in cards)}
    if earlier:
        out["earlier"] = earlier
    return out


# ---------------------------------------------------------------------------
# remember_entity
# ---------------------------------------------------------------------------


class RememberEntityArgs(BaseModel):
    kind: str = Field(description="What it is, lower case and singular: person, place, material, shop, "
                                  "courier... Products are saved with set_item, not here.")
    name: str = Field(description="The name in Latin letters. Put the original-script spelling in aliases.")
    aliases: list[str] = Field(default_factory=list, description="Other names or spellings the owner uses.")
    forget_aliases: list[str] = Field(default_factory=list, description="Other names to stop using for an existing node.")
    phone: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict, description="Loose details, e.g. {\"address\": \"...\"}.")
    ref: str | None = Field(None, description="Id of an existing node to update instead of creating a new one.")
    confidence: float = conf()


@planner("remember_entity", RememberEntityArgs)
async def plan_remember_entity(sc: SellerCtx, a: RememberEntityArgs) -> Plan:
    kind = norm_key(a.kind) or "thing"
    attributes = dict(a.attributes)
    if kind in ROLE_KINDS:
        attributes.setdefault("role", kind)
        kind = "person"
    if kind in ("item", "product"):
        raise ToolProblem("invalid", "Products are saved with set_item (name and price), not remember_entity.")
    name = a.name.strip()
    if not name:
        raise ToolProblem("invalid", "A name is needed.")
    if kind == "person" and is_kin_word(name):
        # "amma", "bhaiya ji", "akka": who the owner means depends on who is speaking. Saving the word
        # as a person would make it the name of one customer for ever.
        raise ToolProblem("invalid", f"'{name}' is a relation word, not a name. Ask the owner who that is, save them"
                                     f" by their name, and then remember that '{name}' means them (remember_vocabulary).")
    phone = norm_phone(a.phone)
    reasons: list[str] = []
    target: dict[str, Any] | None = None

    if a.ref:
        found, _ = await match_entities(sc, a.ref)
        if len(found) != 1:
            raise ToolProblem("not_found", f"No node with id '{a.ref}'.")
        target = found[0]
    else:
        matches, how = await match_entities(sc, name, kinds=[kind])
        if phone:
            same_phone = [e for e in await sc.directory() if e["phone"] == phone]
            if len(same_phone) == 1:
                target = same_phone[0]
        if target is None and how == "exact":
            if len(matches) == 1:
                target = matches[0]
            else:
                raise ToolProblem(
                    "ambiguous", f"There are already {len(matches)} called '{name}'. Ask which one, or whether "
                    "this is someone new, then call again with ref or a fuller name.",
                    candidates=await describe_candidates(sc, matches))
        elif target is None and how in ("partial", "fuzzy"):
            reasons.append(f"'{name}' is close to {matches[0]['name']}, who I already know, so this may be the same {kind}")

    data = {"entity_id": str(target["id"]) if target else None, "kind": kind, "name": name,
            "aliases": [x.strip() for x in a.aliases if x.strip() and x.strip().lower() != name.lower()],
            "phone": phone, "attributes": attributes,
            "forget_aliases": [x.strip() for x in a.forget_aliases if x.strip()]}
    if target:
        changes = []
        if fold(target["name"]) != fold(name):
            changes.append(f"rename to {name}")
        new_aliases = [x for x in data["aliases"] if fold(x) not in {fold(y) for y in target["aliases"]}]
        if new_aliases:
            changes.append("also called " + ", ".join(new_aliases))
        if data["forget_aliases"]:
            changes.append("no longer called " + ", ".join(data["forget_aliases"]))
        if phone and phone != target["phone"]:
            changes.append(f"phone {phone}")
        changes += [f"{k}: {v}" for k, v in attributes.items()]
        summary = f"Update {target['name']}: " + ("; ".join(changes) if changes else "no change")
    else:
        extra = [f"also called {', '.join(data['aliases'])}"] if data["aliases"] else []
        if phone:
            extra.append(f"phone {phone}")
        extra += [f"{k}: {v}" for k, v in attributes.items()]
        summary = f"Remember new {kind} {name}" + (f" ({'; '.join(extra)})" if extra else "")
    return Plan("remember_entity", "low", summary, data, reasons)


@applier("remember_entity")
async def apply_remember_entity(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    if d["entity_id"]:
        row = await sc.conn.fetchrow("select name, aliases, attributes from entities where id = $1", d["entity_id"])
        if row is None:
            raise ToolProblem("not_found", "That node no longer exists.")
        aliases = list(row["aliases"] or [])
        known = {fold(x) for x in aliases} | {fold(d["name"])}
        if fold(row["name"]) != fold(d["name"]) and fold(row["name"]) not in known:
            aliases.append(row["name"])
        for alias in d["aliases"]:
            if fold(alias) not in {fold(x) for x in aliases} and fold(alias) != fold(d["name"]):
                aliases.append(alias)
        dropped = {fold(x) for x in d.get("forget_aliases") or []}
        aliases = [x for x in aliases if fold(x) not in dropped]
        await sc.conn.execute(
            "update entities set name = $2, aliases = $3, attributes = $4, phone = coalesce($5, phone) where id = $1",
            d["entity_id"], d["name"], aliases, {**(row["attributes"] or {}), **d["attributes"]}, d["phone"])
        entity_id, created = d["entity_id"], False
    else:
        entity_id = str(await sc.conn.fetchval(
            "insert into entities (seller_id, kind, name, aliases, phone, attributes, created_by_event_id)"
            " values ($1, $2, $3, $4, $5, $6, $7) returning id",
            sc.seller_id, d["kind"], d["name"], d["aliases"], d["phone"], d["attributes"], sc.call_event_id))
        created = True
    # Nobody floats, whatever the owner calls them: a student, a shop, a school, a place. Products and
    # raw materials are tied in through the catalogue and the stock instead.
    if (created and d["kind"] not in ("item", "material", "batch", "business")) or (
            d["kind"] == "person" and d["attributes"].get("role")):
        await link_to_business(sc, entity_id, d["attributes"].get("role"))
    sc.touch(entity_id)
    await sc.directory(refresh=True)
    queue_embed(sc, [entity_id])
    return {"node": {"id": sid(entity_id), "kind": d["kind"], "name": d["name"]}, "created": created,
            **await details_note(sc, entity_id, new=created)}


@tool(
    "remember_entity", model=RememberEntityArgs, kind="write",
    description="""Add or update a node in the business graph: a person (customer, supplier, helper,
    relative), a place, a raw material, a shop, anything the owner talks about. Use it the moment the
    owner mentions someone or something new, so the graph grows as they speak. An exact name match
    updates the existing node. Products go through set_item instead.""",
)
async def remember_entity(sc: SellerCtx, a: RememberEntityArgs) -> dict[str, Any]:
    return await submit(sc, await plan_remember_entity(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# remember_fact
# ---------------------------------------------------------------------------


class RememberFactArgs(BaseModel):
    subject: str = Field(description="Node id or name. Use 'business' for facts about the business itself: "
                                     "policies, working hours, preferences, rules.")
    predicate: str = Field(description="Property name in snake_case, e.g. prefers_spice, delivery_rule, address.")
    value: str = Field(description="The value. Write numbers as digits.")
    confidence: float = conf()


@planner("remember_fact", RememberFactArgs)
async def plan_remember_fact(sc: SellerCtx, a: RememberFactArgs) -> Plan:
    subject, note = await pick_entity(sc, a.subject, what="person or thing")
    predicate = norm_key(a.predicate)
    if not predicate:
        raise ToolProblem("invalid", "A property name is needed.")
    value = parse_value(a.value)
    current = await sc.conn.fetchrow(
        "select id, object_value from facts where subject_entity_id = $1 and predicate = $2 and valid_to is null",
        subject["id"], predicate)
    data = {"subject_id": str(subject["id"]), "subject_name": subject["name"], "predicate": predicate,
            "subject_kind": subject["kind"],
            "value": value, "replaces": str(current["id"]) if current else None,
            "unchanged": bool(current and current["object_value"] == value)}
    who = "the business" if subject["id"] == sc.business_entity_id else subject["name"]
    summary = f"Remember about {who}: {predicate.replace('_', ' ')} = {value}"
    if current and not data["unchanged"]:
        summary += f" (was {current['object_value']})"
    notes = [note] if note else []
    # A number about the business may be what a reminder's time was worked out for.
    if subject["id"] == sc.business_entity_id and not data["unchanged"]:
        from . import time_tools            # imported here: time_tools itself imports this module
        data["rework"] = await time_tools.plan_rework(sc, predicate, value)
        notes += time_tools.rework_notes(data["rework"])
    return Plan("remember_fact", "low", summary, data, notes=notes)


@applier("remember_fact")
async def apply_remember_fact(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    sc.touch(d["subject_id"])
    if d.get("unchanged"):
        return {"already_known": True}
    fact_id = await sc.conn.fetchval(
        "insert into facts (seller_id, subject_entity_id, predicate, object_value, confidence, confirmed,"
        " source_event_id) values ($1, $2, $3, $4, 1.0, true, $5) returning id",
        sc.seller_id, d["subject_id"], d["predicate"], d["value"], sc.call_event_id)
    if d.get("replaces"):
        await sc.conn.execute(
            "update facts set valid_to = now(), superseded_by = $2 where id = $1 and valid_to is null",
            d["replaces"], fact_id)
    queue_embed(sc, [d["subject_id"]], [fact_id])
    # A phone number said as a fact is still the person's number: WhatsApp links look for it on the person.
    said_phone = d["predicate"] in ("phone", "mobile", "phone_number", "mobile_number", "whatsapp", "contact_number")
    if said_phone and d.get("subject_kind") == "person" and norm_phone(str(d["value"])):
        await sc.conn.execute("update entities set phone = $2 where id = $1 and coalesce(phone, '') = ''",
                              d["subject_id"], norm_phone(str(d["value"])))
    # "Ravi's role is tenant" said as a fact is still his role: it goes on the person, where everything looks for it.
    told_role = (d["predicate"] == "role" and d.get("subject_kind") == "person"
                 and await give_role(sc, d["subject_id"], str(d["value"]), replace=True))
    out = {"fact": {"about": d["subject_name"], "predicate": d["predicate"], "value": d["value"]},
           "replaced_older_value": bool(d.get("replaces")),
           **await details_note(sc, d["subject_id"], new=bool(told_role))}
    if d.get("rework"):
        from . import time_tools
        out["moved"] = await time_tools.apply_rework(sc, d["rework"])
    return out


@tool(
    "remember_fact", model=RememberFactArgs, kind="write",
    description="""Save a property of a node: a preference, an address, a rule, a measurement, a habit.
    Examples: Sunitha prefers_spice = low; business delivery_rule = no COD outside Telangana; business
    confirmation_policy = ask. A new value for the same property replaces the old one and keeps its
    history. For a relation between two nodes use link instead. A number about the business that other
    things rest on (people_eating, tenants) is saved here too: when it changes, reminders worked out for
    the old number are moved, and the result lists them under "moved".""",
)
async def remember_fact(sc: SellerCtx, a: RememberFactArgs) -> dict[str, Any]:
    return await submit(sc, await plan_remember_fact(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# notice_facts: things said in passing
# ---------------------------------------------------------------------------


class NoticedFact(BaseModel):
    subject: str = Field(description="'business', or the name of a person or thing the owner mentioned.")
    predicate: str | None = None
    value: str | None = None
    role: str | None = Field(None, description="customer, supplier, helper or delivery_person, when the owner said so.")


class NoticeArgs(BaseModel):
    facts: list[NoticedFact] = Field(default_factory=list)


@tool(
    "notice_facts", model=NoticeArgs, scope="ops", kind="write",
    description="""Channel use: things the owner said in passing that the reply did not save, proposed by
    a second look at their message. Code keeps a fact only when the owner's own words support it. It
    never changes what is already saved, never creates a person, and never asks a question.""",
)
async def notice_facts(sc: SellerCtx, a: NoticeArgs) -> dict[str, Any]:
    if sc.turn_id is None:
        raise ToolProblem("invalid", "This belongs to one message of a conversation.")
    message = await sc.conn.fetchrow(
        "select payload->>'text' as text, payload->>'source' as source from events where id = $1 and kind = 'message_in'",
        sc.turn_id)
    if message is None:
        raise ToolProblem("not_found", "No such turn.")
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, str]] = []
    if message["source"] == "photo":      # what a photo says is confirmed by the owner, never noted silently
        return {"status": "ok", "kept": [], "dropped": [{"about": f.subject, "why": "read from a photo"} for f in a.facts]}
    text = message["text"] or ""
    said, words, plain = spoken_numbers(text), fold(text).split(), text.lower()

    for f in a.facts[:6]:
        name = f.subject.strip()
        if name.lower() in ("business", "the business", "my business", "shop", "the shop"):
            subject = {"id": sc.business_entity_id, "name": "business"}
        else:
            if best_mention([name], words)[0] < MENTION_THRESHOLD:
                dropped.append({"about": name, "why": "the owner did not mention them in this message"})
                continue
            matches, _ = await match_entities(sc, name, exclude=("business",))
            if len(matches) != 1:
                dropped.append({"about": name, "why": "not exactly one person or thing I know by that name"})
                continue
            subject = matches[0]
        role = (f.role or "").strip().lower()
        if role in ROLE_RELATIONS and subject["id"] != sc.business_entity_id:
            before = await sc.conn.fetchval("select attributes->>'role' from entities where id = $1", subject["id"])
            await give_role(sc, subject["id"], role)        # only fills in a role that was missing
            if not before and await sc.conn.fetchval(
                    "select attributes->>'role' from entities where id = $1", subject["id"]) == role:
                kept.append({"about": subject["name"], "role": role})
                sc.touch(subject["id"])
        if not f.predicate or not f.value:
            continue
        predicate, value = norm_key(f.predicate)[:40], f.value.strip()[:200]
        if not predicate or not value:
            continue
        if spoken_numbers(value) - said:
            dropped.append({"about": subject["name"], "why": f"a figure in '{value}' is not in the owner's message"})
            continue
        if ("@" in value or "://" in value or predicate.startswith("upi")) and value.lower() not in plain:
            dropped.append({"about": subject["name"], "why": "an address or id must be exactly as the owner wrote it"})
            continue
        known = await sc.conn.fetch(
            "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null", subject["id"])
        if any(k["predicate"] == predicate or fold(str(k["object_value"])) == fold(value) for k in known):
            dropped.append({"about": subject["name"], "why": "already known"})
            continue
        await apply_remember_fact(sc, {"subject_id": str(subject["id"]), "subject_name": subject["name"],
                                       "predicate": predicate, "value": parse_value(value), "replaces": None})
        kept.append({"about": subject["name"], "predicate": predicate, "value": value})
    out: dict[str, Any] = {"status": "ok", "kept": kept, "dropped": dropped}
    if kept:
        out["summary"] = "Also noted: " + "; ".join(
            f"{k['about']} {k['predicate'].replace('_', ' ')} = {k['value']}" if "predicate" in k
            else f"{k['about']} is a {k['role'].replace('_', ' ')}" for k in kept)
    return out


# ---------------------------------------------------------------------------
# link
# ---------------------------------------------------------------------------


class LinkArgs(BaseModel):
    source: str = Field(description="Node id or name the relation starts from. 'business' means the business.")
    relation: str = Field(description="snake_case relation read from source to target: supplies, lives_in, "
                                      "delivers_in, sister_of, works_for, referred_by.")
    target: str = Field(description="Node id or name the relation points to.")
    source_kind: str | None = Field(None, description="If the source is new, its kind, and it will be created.")
    target_kind: str | None = Field(None, description="If the target is new, its kind, and it will be created.")
    attributes: dict[str, Any] = Field(default_factory=dict, description="Details of the relation, e.g. {\"price_per_kg\": 60}.")
    confidence: float = conf()


async def _end(sc: SellerCtx, ref: str, kind: str | None, side: str) -> dict[str, Any]:
    entity, _ = await pick_entity(sc, ref, what="node", required=False)
    if entity:
        return {"id": str(entity["id"]), "name": entity["name"], "new": None}
    if not kind:
        raise ToolProblem("not_found", f"I don't know '{ref}'. Give {side}_kind to create it, or save it first.")
    k = norm_key(kind)
    role = None
    if k in ROLE_KINDS:
        role, k = k, "person"
    return {"id": None, "name": ref.strip(), "new": {"kind": k, "role": role}}


@planner("link", LinkArgs)
async def plan_link(sc: SellerCtx, a: LinkArgs) -> Plan:
    relation = norm_key(a.relation)
    if not relation:
        raise ToolProblem("invalid", "A relation name is needed.")
    source = await _end(sc, a.source, a.source_kind, "source")
    target = await _end(sc, a.target, a.target_kind, "target")
    if source["id"] and source["id"] == target["id"]:
        raise ToolProblem("invalid", "A node cannot be linked to itself.")
    summary = f"Remember: {source['name']} {relation.replace('_', ' ')} {target['name']}"
    if a.attributes:
        summary += " (" + ", ".join(f"{k}: {v}" for k, v in a.attributes.items()) + ")"
    created = [f"new {end['new']['kind']} {end['name']}" for end in (source, target) if end["new"]]
    if created:
        summary += "; adds " + " and ".join(created)
    return Plan("link", "low", summary,
                {"source": source, "relation": relation, "target": target, "attributes": dict(a.attributes)})


@applier("link")
async def apply_link(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    ids = []
    for end in (d["source"], d["target"]):
        if end["id"] is None:
            attrs = {"role": end["new"]["role"]} if end["new"].get("role") else {}
            end["id"] = str(await sc.conn.fetchval(
                "insert into entities (seller_id, kind, name, attributes, created_by_event_id)"
                " values ($1, $2, $3, $4, $5) returning id",
                sc.seller_id, end["new"]["kind"], end["name"], attrs, sc.call_event_id))
        ids.append(end["id"])
    edge_id, created = await ensure_edge(sc, ids[0], d["relation"], ids[1], d["attributes"])
    business = str(sc.business_entity_id or "")
    joined: dict[str, Any] = {}
    if business in (str(ids[0]), str(ids[1])) and d["relation"] != NEUTRAL_RELATION:
        # A real relation to the business replaces the plain "known_to" placeholder.
        other = ids[1] if str(ids[0]) == business else ids[0]
        await sc.conn.execute(
            "update edges set valid_to = now() where valid_to is null and relation = $3"
            " and from_entity_id = $1 and to_entity_id = $2", other, business, NEUTRAL_RELATION)
        gave = await give_role(sc, other, role_from_relation(d["relation"]))
        if gave or any(end["new"] for end in (d["source"], d["target"]) if end["id"] == str(other)):
            joined = await details_note(sc, other, new=True)
    for end, other in ((d["source"], d["target"]), (d["target"], d["source"])):
        if end["new"] and end["new"]["kind"] == "person" and str(other["id"]) != str(sc.business_entity_id):
            await link_to_business(sc, end["id"], end["new"].get("role"))
    await sc.directory(refresh=True)
    queue_embed(sc, ids)
    return {"link": {"id": sid(edge_id), "source": d["source"]["name"], "relation": d["relation"],
                     "target": d["target"]["name"]}, "created": created, **joined}


@tool(
    "link", model=LinkArgs, kind="write",
    description="""Connect two nodes in the business graph with a named relation: Sai supplies raw
    mango; Sunitha lives_in Kukatpally; Ravi delivers_in Kukatpally; Lakshmi sister_of Sunitha. Give
    source_kind or target_kind to create a node that does not exist yet in the same call. Use it
    whenever the owner says how two people or things are connected.""",
)
async def link(sc: SellerCtx, a: LinkArgs) -> dict[str, Any]:
    return await submit(sc, await plan_link(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# remember_vocabulary
# ---------------------------------------------------------------------------


class VocabularyArgs(BaseModel):
    phrase: str = Field(description="The owner's own word or phrase, as they say it.")
    means: str = Field(description="What it means in plain words, e.g. '500g jar' or 'repeat the last order'.")
    entity: str | None = Field(None, description="The node this phrase names, if it names one.")
    confidence: float = conf()


@planner("remember_vocabulary", VocabularyArgs)
async def plan_vocabulary(sc: SellerCtx, a: VocabularyArgs) -> Plan:
    phrase = a.phrase.strip()
    if not phrase:
        raise ToolProblem("invalid", "A phrase is needed.")
    entity = None
    if a.entity:
        entity, _ = await pick_entity(sc, a.entity, what="node")
    summary = f"Remember that \"{phrase}\" means {entity['name'] if entity else a.means}"
    return Plan("remember_vocabulary", "low", summary,
                {"phrase": phrase, "means": a.means.strip(), "entity_id": str(entity["id"]) if entity else None,
                 "entity_name": entity["name"] if entity else None})


@applier("remember_vocabulary")
async def apply_vocabulary(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    existing = await sc.conn.fetchval(
        "select id from vocabulary where lower(phrase) = lower($1) and target_entity_id is not distinct from $2"
        " and target_kind <> 'not_entity'", d["phrase"], d["entity_id"])
    if d["entity_id"]:
        await sc.conn.execute(
            "delete from vocabulary where lower(phrase) = lower($1) and target_entity_id = $2 and target_kind = 'not_entity'",
            d["phrase"], d["entity_id"])
    if existing:
        await sc.conn.execute(
            "update vocabulary set target_value = $2, confirmed = true, last_used_at = now() where id = $1",
            existing, {"meaning": d["means"]})
    else:
        await sc.conn.execute(
            "insert into vocabulary (seller_id, phrase, language, target_kind, target_entity_id, target_value,"
            " confirmed, source_event_id) values ($1, $2, $3, $4, $5, $6, true, $7)",
            sc.seller_id, d["phrase"], sc.seller["primary_language"], "entity" if d["entity_id"] else "value",
            d["entity_id"], {"meaning": d["means"]}, sc.call_event_id)
    if d["entity_id"]:
        await sc.conn.execute(
            "update entities set aliases = array_append(aliases, $2) where id = $1 and not ($2 = any(aliases))",
            d["entity_id"], d["phrase"])
        sc.touch(d["entity_id"])
        await sc.directory(refresh=True)
        queue_embed(sc, [d["entity_id"]])
    return {"word": {"phrase": d["phrase"], "means": d["entity_name"] or d["means"]}}


@tool(
    "remember_vocabulary", model=VocabularyArgs, kind="write",
    description="""Save one of the owner's own words so it is understood next time: "pedda dabba" means
    the 500g jar; "same as last time" means repeat the last order. Use it when the owner explains what
    a word means or confirms your guess about it.""",
)
async def remember_vocabulary(sc: SellerCtx, a: VocabularyArgs) -> dict[str, Any]:
    return await submit(sc, await plan_vocabulary(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# forget
# ---------------------------------------------------------------------------


class ForgetArgs(BaseModel):
    what: Literal["node", "fact", "link", "word"]
    subject: str = Field(description="Node id or name. For a word, the phrase itself.")
    predicate: str | None = Field(None, description="For a fact: which property to forget.")
    relation: str | None = Field(None, description="For a link: the relation name.")
    target: str | None = Field(None, description="For a link: the node at the other end.")
    erase: bool = Field(False, description="For a node: true deletes the person's data for good (their orders "
                                           "stay, without the name). false only archives.")
    confidence: float = conf()


@planner("forget", ForgetArgs)
async def plan_forget(sc: SellerCtx, a: ForgetArgs) -> Plan:
    if a.what == "word":
        row = await sc.conn.fetchrow(
            "select id, phrase from vocabulary where lower(phrase) = lower($1) and target_kind <> 'not_entity'", a.subject.strip())
        if row is None:
            raise ToolProblem("not_found", f"I have no saved word '{a.subject}'.")
        return Plan("forget", "destructive", f"Forget the word \"{row['phrase']}\"",
                    {"what": "word", "vocabulary_id": str(row["id"]), "phrase": row["phrase"]})
    subject, _ = await pick_entity(sc, a.subject, what="node")
    if a.what == "node":
        if subject["id"] == sc.business_entity_id:
            raise ToolProblem("invalid", "The business itself cannot be forgotten here.")
        verb = "Permanently delete" if a.erase else "Archive"
        return Plan("forget", "destructive", f"{verb} {subject['kind']} {subject['name']}",
                    {"what": "node", "entity_id": str(subject["id"]), "name": subject["name"], "erase": a.erase})
    if a.what == "fact":
        predicate = norm_key(a.predicate or "")
        row = await sc.conn.fetchrow(
            "select id, object_value from facts where subject_entity_id = $1 and predicate = $2 and valid_to is null",
            subject["id"], predicate)
        if row is None:
            raise ToolProblem("not_found", f"Nothing saved as '{predicate}' for {subject['name']}.")
        return Plan("forget", "destructive",
                    f"Forget that {subject['name']} {predicate.replace('_', ' ')} = {row['object_value']}",
                    {"what": "fact", "fact_id": str(row["id"]), "entity_id": str(subject["id"])})
    other, _ = await pick_entity(sc, a.target or "", what="node")
    relation = norm_key(a.relation or "")
    row = await sc.conn.fetchrow(
        "select id from edges where valid_to is null and relation = $3 and"
        " ((from_entity_id = $1 and to_entity_id = $2) or (from_entity_id = $2 and to_entity_id = $1))",
        subject["id"], other["id"], relation)
    if row is None:
        raise ToolProblem("not_found", f"No link '{relation}' between {subject['name']} and {other['name']}.")
    return Plan("forget", "destructive",
                f"Forget that {subject['name']} {relation.replace('_', ' ')} {other['name']}",
                {"what": "link", "edge_id": str(row["id"]), "entity_ids": [str(subject["id"]), str(other["id"])]})


@applier("forget")
async def apply_forget(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    if d["what"] == "word":
        await sc.conn.execute(
            "update entities set aliases = array_remove(aliases, $1) where id in"
            " (select target_entity_id from vocabulary where id = $2)", d["phrase"], d["vocabulary_id"])
        await sc.conn.execute("delete from vocabulary where id = $1", d["vocabulary_id"])
    elif d["what"] == "node":
        if d["erase"]:
            await sc.conn.execute("delete from entities where id = $1", d["entity_id"])
        else:
            await sc.conn.execute("update entities set status = 'archived' where id = $1", d["entity_id"])
            sc.touch(d["entity_id"])
        await sc.directory(refresh=True)
    elif d["what"] == "fact":
        await sc.conn.execute("update facts set valid_to = now() where id = $1", d["fact_id"])
        sc.touch(d["entity_id"])
        queue_embed(sc, [d["entity_id"]])
    else:
        await sc.conn.execute("update edges set valid_to = now() where id = $1", d["edge_id"])
        sc.touch(*d["entity_ids"])
        queue_embed(sc, d["entity_ids"])
    return {"forgotten": d["what"]}


@tool(
    "forget", model=ForgetArgs, kind="write", destructive=True,
    description="""Remove something from memory: a node, one property of a node, a link between two
    nodes, or a saved word. Always asks the owner first. For a person who wants their data gone, use
    what=node with erase=true.""",
)
async def forget(sc: SellerCtx, a: ForgetArgs) -> dict[str, Any]:
    return await submit(sc, await plan_forget(sc, a), a.confidence, a)
