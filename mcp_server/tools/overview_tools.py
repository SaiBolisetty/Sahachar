"""The operator's view of every business: where each stands, without reading anyone's words.

sellers_overview  one row a business: owner, language, whether onboarded and signed in, when last heard and by
                  which channel, this month's orders and takings, orders from the shop page, helpers, spend.
learned_words     the words the assistant has learned for one business (what speech hints come from).
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..registry import Identity, tool
from ..util import jsonable


class Empty(BaseModel):
    pass


@tool("sellers_overview", model=Empty, scope="ops", kind="read", needs_seller=False, log=False,
      description="Operator use: every business with its state, last activity, this month's figures and spend. No owner's words.")
async def sellers_overview(app: Any, identity: Identity, a: Empty) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select s.id, s.business_name, s.display_name, s.phone, s.primary_language, s.created_at, s.onboarded_at,"
            " l.pin_hash is not null as signed_up, l.invite_nonce is not null as invited,"
            " (select max(e.occurred_at) from events e where e.seller_id = s.id and e.kind = 'message_in') as last_at,"
            " (select e.channel from events e where e.seller_id = s.id and e.kind = 'message_in' order by e.occurred_at desc limit 1) as last_channel,"
            " (select count(*) from orders o where o.seller_id = s.id and o.status <> 'cancelled'"
            "    and o.placed_at >= date_trunc('month', now())) as orders_month,"
            " (select coalesce(sum(o.total_inr), 0) from orders o where o.seller_id = s.id and o.status <> 'cancelled'"
            "    and o.placed_at >= date_trunc('month', now())) as value_month,"
            " (select count(*) from orders o where o.seller_id = s.id and o.attributes ? 'page'"
            "    and o.placed_at >= date_trunc('month', now())) as page_orders_month,"
            " (select count(*) from helpers h where h.seller_id = s.id and h.removed_at is null) as helpers,"
            " (select coalesce(sum(u.cost_inr), 0) from usage_monthly u where u.seller_id = s.id"
            "    and u.month = date_trunc('month', now())::date) as spend_month,"
            " (select coalesce(sum(u.turns), 0) from usage_monthly u where u.seller_id = s.id"
            "    and u.month = date_trunc('month', now())::date) as turns_month,"
            " exists(select 1 from consents c where c.seller_id = s.id and c.purpose = 'owner_terms' and c.revoked_at is null) as consented"
            " from sellers s left join owner_logins l on l.seller_id = s.id order by coalesce("
            "   (select max(e.occurred_at) from events e where e.seller_id = s.id and e.kind = 'message_in'), s.created_at) desc")
    out = []
    for r in rows:
        state = ("not invited" if not (r["signed_up"] or r["invited"]) else "invited, not opened" if not r["signed_up"]
                 else "getting to know" if r["onboarded_at"] is None else "onboarded")
        out.append({"id": str(r["id"]), "business": r["business_name"], "owner": r["display_name"], "phone": r["phone"],
                    "language": r["primary_language"], "state": state, "consented": r["consented"],
                    "last_at": r["last_at"], "last_channel": r["last_channel"], "orders_month": r["orders_month"],
                    "value_month": r["value_month"], "page_orders_month": r["page_orders_month"], "helpers": r["helpers"],
                    "spend_month": r["spend_month"], "turns_month": r["turns_month"],
                    "test": "(test)" in (r["business_name"] or "").lower()})
    return {"status": "ok", "businesses": jsonable(out)}


class SellerArg(BaseModel):
    seller_id: str = Field(min_length=4, max_length=64)


@tool("learned_words", model=SellerArg, scope="ops", kind="read", needs_seller=False, log=False,
      description="Operator use: the words learned for one business, most used first, and the ones never to guess.")
async def learned_words(app: Any, identity: Identity, a: SellerArg) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select v.phrase, v.target_kind, v.target_value, v.hit_count, v.miss_count, v.confirmed, e.name as target"
            " from vocabulary v left join entities e on e.id = v.target_entity_id where v.seller_id = $1::uuid"
            " order by v.hit_count desc, v.created_at desc limit 60", a.seller_id)
    return {"status": "ok", "words": jsonable([
        {"phrase": r["phrase"], "means": r["target"] or (r["target_value"] if r["target_kind"] != "not_entity" else None),
         "kind": r["target_kind"], "used": r["hit_count"], "missed": r["miss_count"], "confirmed": r["confirmed"]} for r in rows])}
