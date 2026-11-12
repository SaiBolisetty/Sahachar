"""Learning from use: the owner's words become the business's memory.

Three small pieces, all of them code, none of them a bigger model:

- `remember_heard`: when the owner confirms that what they said ("Soneeta") meant a known person or
  product (Sunitha), the spelling is kept as an alias and as a confirmed vocabulary entry. The next
  time it is said, it matches at once, in matching and in the context, without a question.
- `learn_from_confirmation`: works that out from any answered question: the names in the proposed
  arguments against the one entity the plan resolved to. Only an owner's yes or edit teaches; a
  guess the assistant acted on by itself does not.
- `near_names` and `owner_examples`: for the next message, which known names it almost says (one
  letter off, after folding), and how this owner phrased the same kind of thing before, with what
  was done then, so the assistant adapts to the person rather than to the language in general.

Kinship words (amma, anna, bhaiya) are never learned as names: they are relations.
"""
from __future__ import annotations

import json
from typing import Any

from .registry import SellerCtx
from .util import fold, looks_like_id, skeleton

# Words that name a relation, not a person. In speech they stand for someone; as names they are wrong.
KIN_WORDS = {
    # Telugu
    "amma", "nanna", "anna", "akka", "chelli", "tammudu", "mama", "atta", "bava", "vadina", "maridi", "ammamma",
    "nanamma", "tatayya", "tata", "babai", "pinni", "peddamma", "peddananna", "alludu", "kodalu", "bharya", "bhartha",
    "mogudu", "pellam", "koduku", "kuthuru", "manavadu", "manavaralu",
    # Hindi / Urdu
    "mummy", "papa", "maa", "pita", "bhai", "bhaiya", "didi", "behen", "bahen", "bhabhi", "jiju", "chacha", "chachi",
    "mausi", "mama", "mami", "bua", "phupha", "dada", "dadi", "nana", "nani", "beta", "beti", "bahu", "damad", "sasur",
    "saas", "patni", "pati", "biwi", "shauhar", "abbu", "ammi",
    # English as spoken here
    "mother", "father", "mom", "dad", "brother", "sister", "uncle", "aunty", "aunt", "wife", "husband", "son",
    "daughter", "grandma", "grandpa", "madam", "sir",
}
HONORIFICS = {"garu", "gaaru", "ji", "sahab", "saab", "bhai", "anna", "akka", "amma", "madam", "sir", "mr", "mrs", "ms"}
NAME_FIELDS = ("counterparty", "customer", "person", "to", "about", "subject", "name", "who", "supplier")
ID_SUFFIXES = ("party_id", "customer_id", "person_id", "about_entity_id", "entity_id", "to_id", "subject_id",
               "supplier_id")
NOT_A_TARGET = ("business_entity_id",)


KIN_FOLDED = {fold(w) for w in KIN_WORDS}
HONORIFICS_FOLDED = {fold(w) for w in HONORIFICS}


def is_kin_word(name: str) -> bool:
    """True when the name is nothing but relation words and honorifics (amma, bhaiya ji, akka garu)."""
    words = fold(name).split()
    return bool(words) and all(w in KIN_FOLDED or w in HONORIFICS_FOLDED for w in words)


def edit_distance(a: str, b: str, limit: int = 1) -> int:
    """Levenshtein distance, stopping early once it exceeds `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        best = i
        for j, cb in enumerate(b, 1):
            cost = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            current.append(cost)
            best = min(best, cost)
        if best > limit:
            return limit + 1
        previous = current
    return previous[-1]


async def remember_heard(sc: SellerCtx, heard: str, entity_id: Any, how: str = "confirmed") -> bool:
    """Keep `heard` as a way this owner refers to the entity. Returns True when something new was kept."""
    heard = " ".join((heard or "").split())
    key = fold(heard)
    if len(key) < 3 or key.replace(" ", "").isdigit() or looks_like_id(heard) or is_kin_word(heard):
        return False
    row = await sc.conn.fetchrow("select name, aliases from entities where id = $1 and status = 'active'", entity_id)
    if row is None:
        return False
    # A short form of the name itself ("Sai" for Sai Kumar, "Lakshmi" for Lakshmi Devi) is not a new
    # spelling: learning it would make the next "Sai" resolve without the question it deserves.
    if set(key.split()) <= set(fold(row["name"]).split()):
        return False
    # Nor is a spelling that fits somebody else too: that stays a question for code to ask.
    others = 0
    for e in await sc.directory():
        if str(e["id"]) == str(entity_id) or e["kind"] in ("item", "material", "batch", "business"):
            continue
        words = set()
        for n in (e["name"], *e["aliases"]):
            words |= set(fold(n).split())
        if set(key.split()) <= words:
            others += 1
    if others:
        return False
    known = {fold(row["name"]), *(fold(x) for x in row["aliases"] or [])}
    if key in known:
        # already a known spelling: count the use, nothing else
        await sc.conn.execute(
            "update vocabulary set hit_count = hit_count + 1, last_used_at = now()"
            " where target_entity_id = $1 and lower(phrase) = lower($2)", entity_id, heard)
        return False
    existing = await sc.conn.fetchval(
        "select id from vocabulary where lower(phrase) = lower($1) and target_entity_id = $2 and target_kind <> 'not_entity'",
        heard, entity_id)
    await sc.conn.execute(
        "delete from vocabulary where lower(phrase) = lower($1) and target_entity_id = $2 and target_kind = 'not_entity'",
        heard, entity_id)
    if existing:
        await sc.conn.execute(
            "update vocabulary set confirmed = true, hit_count = hit_count + 1, last_used_at = now() where id = $1", existing)
    else:
        await sc.conn.execute(
            "insert into vocabulary (seller_id, phrase, language, target_kind, target_entity_id, target_value, confirmed,"
            " hit_count, last_used_at, source_event_id) values ($1, $2, $3, 'entity', $4, $5, true, 1, now(), $6)",
            sc.seller_id, heard, sc.seller["primary_language"], entity_id, {"meaning": row["name"], "how": how},
            sc.call_event_id)
    await sc.conn.execute(
        "update entities set aliases = array_append(aliases, $2) where id = $1 and not ($2 = any(aliases))",
        entity_id, heard)
    sc.touch(entity_id)
    await sc.directory(refresh=True)
    return True


def _targets(plan_data: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for key, value in (plan_data or {}).items():
        if key in NOT_A_TARGET or not isinstance(value, str) or not looks_like_id(value) or len(value) < 32:
            continue
        if key.endswith(ID_SUFFIXES):
            out.add(value)
    return out


async def learn_from_confirmation(sc: SellerCtx, tool_name: str, args: dict[str, Any] | None,
                                  plan_data: dict[str, Any] | None, edits: dict[str, Any] | None = None) -> list[str]:
    """After the owner's yes (or edit): the names they said, as spellings of the one thing the plan
    resolved to. With an edit, the original spelling is what was heard and the edited plan says what
    was meant. Returns the spellings kept."""
    args = args or {}
    targets = _targets(plan_data or {})
    if len(targets) != 1:
        return []
    target = next(iter(targets))
    learned: list[str] = []
    for field in NAME_FIELDS:
        said = args.get(field)
        if not isinstance(said, str) or not said.strip() or looks_like_id(said):
            continue
        if edits and field in edits and isinstance(edits[field], str) and fold(edits[field]) == fold(said):
            continue
        if await remember_heard(sc, said, target, how=f"{tool_name}:{'edit' if edits and field in edits else 'yes'}"):
            learned.append(said.strip())
    return learned


NOT_KIND = "not_entity"          # a vocabulary row that says a spelling does NOT mean an entity
REJECTIONS_TO_COUNT = 2          # one "no" may be about the amount; two about the same pair is a pattern


async def learn_from_rejection(sc: SellerCtx, tool_name: str, args: dict[str, Any] | None,
                               plan_data: dict[str, Any] | None) -> list[str]:
    """After the owner's no: a name they said that the plan had resolved to somebody by guessing (it
    is not that person's name or alias) is noted against that person. One no is only noted; after
    the second, the guess is no longer offered. A later yes or edit for the same pair clears it."""
    args = args or {}
    targets = _targets(plan_data or {})
    if len(targets) != 1:
        return []
    target = next(iter(targets))
    row = await sc.conn.fetchrow("select name, aliases from entities where id = $1", target)
    if row is None:
        return []
    known = {fold(row["name"])} | {fold(a) for a in (row["aliases"] or [])}
    noted: list[str] = []
    for field in NAME_FIELDS:
        said = args.get(field)
        if not isinstance(said, str) or not said.strip() or looks_like_id(said) or fold(said) in known:
            continue                                   # they said the right name: the no was about something else
        existing = await sc.conn.fetchval(
            "select id from vocabulary where lower(phrase) = lower($1) and target_entity_id = $2 and target_kind = $3",
            said.strip(), target, NOT_KIND)
        if existing:
            await sc.conn.execute(
                "update vocabulary set miss_count = miss_count + 1, last_used_at = now() where id = $1", existing)
        else:
            await sc.conn.execute(
                "insert into vocabulary (seller_id, phrase, language, target_kind, target_entity_id, target_value,"
                " confirmed, miss_count, source_event_id) values ($1, $2, $3, $4, $5, $6, false, 1, $7)",
                sc.seller_id, said.strip(), sc.seller["primary_language"], NOT_KIND, target,
                {"not": row["name"], "how": f"{tool_name}:no"}, sc.call_event_id)
        noted.append(said.strip())
    return noted


async def rejected_spellings(sc: SellerCtx) -> dict[str, set[str]]:
    """entity id -> folded spellings the owner has said, twice or more, do not mean that entity."""
    rows = await sc.conn.fetch(
        "select phrase, target_entity_id from vocabulary where target_kind = $1 and miss_count >= $2",
        NOT_KIND, REJECTIONS_TO_COUNT)
    out: dict[str, set[str]] = {}
    for r in rows:
        out.setdefault(str(r["target_entity_id"]), set()).update(fold(r["phrase"]).split())
    return out


def _same_bones(a: str, b: str) -> bool:
    """Two folded words of five letters or more with the same consonants in the same order: an
    English word heard in an Indic script ("tredars" for traders, "ardar" for order)."""
    return len(a) >= 5 and len(b) >= 5 and len(skeleton(a)) >= 3 and skeleton(a) == skeleton(b)


async def near_names(sc: SellerCtx, text: str, limit: int = 4) -> list[dict[str, Any]]:
    """Known names the message almost says: a word one letter away (after folding) from a name or
    alias of five letters or more, when the exact name is not in the message."""
    tokens = [t for t in fold(text).split() if len(t) >= 5 and not t.isdigit()]
    if not tokens:
        return []
    rejected = await rejected_spellings(sc)
    found: list[dict[str, Any]] = []
    for e in await sc.directory():
        if e["id"] == sc.business_entity_id:
            continue
        for name in (e["name"], *e["aliases"]):
            for word in fold(name).split():
                if len(word) < 5:
                    continue
                if word in tokens:
                    break                                                 # said exactly: not a near miss
                hit = next((t for t in tokens if t not in rejected.get(str(e["id"]), set())
                            and (edit_distance(t, word) <= 1 or _same_bones(t, word))), None)
                if hit:
                    found.append({"id": str(e["id"]), "kind": e["kind"], "name": e["name"], "heard": hit, "score": 0.8})
                    break
            else:
                continue
            break
    seen: set[str] = set()
    out = []
    for f in found:
        if f["id"] not in seen:
            seen.add(f["id"])
            out.append(f)
    return out[:limit]


COMPACT_KEYS = ("counterparty", "customer", "person", "to", "item", "name", "amount_inr", "qty", "lines", "title", "when",
                "due", "direction", "kind", "predicate", "value")


def _compact(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    parts = []
    for k in COMPACT_KEYS:
        if k in args and args[k] not in (None, "", [], {}):
            v = args[k]
            if k == "lines" and isinstance(v, list):
                v = ", ".join(f"{x.get('qty')} {x.get('item')}" for x in v if isinstance(x, dict))
            parts.append(f"{k}={json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}")
    return " ".join(parts)[:140]


async def owner_examples(sc: SellerCtx, text: str, limit: int = 3) -> list[str]:
    """How this owner said similar things before, and what was done: the nearest earlier messages
    (by shared words) whose tools went through and were not undone or corrected."""
    words = {t for t in fold(text).split() if len(t) >= 3}
    if not words:
        return []
    rows = await sc.conn.fetch(
        "select t.payload->>'text' as said,"
        " (select json_agg(json_build_object('tool', k.payload->>'tool', 'args', k.payload->'args') order by k.occurred_at)"
        "   from events k where k.parent_event_id = t.id and k.kind = 'tool_call'"
        "   and exists (select 1 from events r where r.parent_event_id = k.id and r.kind = 'tool_result'"
        "               and r.payload->>'status' in ('done', 'ok'))) as calls"
        " from events t where t.kind = 'message_in' and t.occurred_at > now() - interval '120 days'"
        " and coalesce(t.payload->>'text', '') <> '' and left(t.payload->>'text', 1) <> '('"
        " order by t.occurred_at desc limit 200")
    scored = []
    for r in rows:
        calls = json.loads(r["calls"]) if isinstance(r["calls"], str) else (r["calls"] or [])
        calls = [c for c in calls if c.get("tool") not in ("confirm", "undo_last", "correct_money", "recall", "compute",
                                                           "turn_begin", "turn_end")]
        if not calls or fold(r["said"]) == fold(text):
            continue
        if any(c.get("tool", "").startswith(("correct_", "undo")) for c in calls):
            continue
        said_words = {t for t in fold(r["said"]).split() if len(t) >= 3}
        if not said_words:
            continue
        overlap = len(words & said_words) / len(words | said_words)
        if overlap >= 0.2:
            scored.append((overlap, r["said"], calls))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, said, calls in scored[:limit]:
        done = "; ".join(f"{c['tool']}({_compact(c.get('args'))})" for c in calls[:3])
        out.append(f"- owner: \"{said[:160]}\" -> {done}")
    return out
