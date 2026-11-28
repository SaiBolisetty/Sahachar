"""Commerce tools: set_item, set_recipe, record_order, update_order, record_money, record_stock_move.

Every rupee and every gram is computed here or in the database. The model supplies who,
what and how many; never a total.
"""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..learning import is_kin_word
from ..lexicon import translations
from ..memory import details_note, ensure_edge, link_to_business, queue_embed
from ..policy import Plan, applier, planner, submit
from ..refs import NOT_A_PARTY, check_choice, match_entities, pick_entity, pick_order
from ..registry import SellerCtx, ToolProblem, tool
from ..timeparse import WhenError, human, parse_when
from ..util import clean_id, fold, inr, qty_str, sid
from .files_tools import forget_if_unused
from .memory_tools import ROLE_KINDS, conf, norm_key, norm_phone

CENT = Decimal("0.01")
OPEN_STATUSES = ("received", "confirmed", "in_production", "packed", "shipped")
STATUS_WORDS = {
    "new": "received", "received": "received", "confirm": "confirmed", "confirmed": "confirmed", "ok": "confirmed",
    "making": "in_production", "in_production": "in_production", "production": "in_production",
    "cooking": "in_production", "preparing": "in_production",
    "ready": "packed", "pack": "packed", "packed": "packed",
    "ship": "shipped", "shipped": "shipped", "dispatch": "shipped", "dispatched": "shipped", "sent": "shipped",
    "courier": "shipped",
    "deliver": "delivered", "delivered": "delivered", "done": "delivered", "completed": "delivered",
    "complete": "delivered", "handed_over": "delivered",
    "cancel": "cancelled", "cancelled": "cancelled", "canceled": "cancelled",
}


def D(value: Any) -> Decimal:
    return Decimal(str(value))


def money(value: Any) -> Decimal:
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


async def create_node(sc: SellerCtx, kind: str, name: str, attributes: dict[str, Any] | None = None,
                      phone: str | None = None, aliases: list[str] | None = None) -> str:
    # "Amma", "bhaiya ji", "akka" name a relation, not a person. One is never created by that word:
    # the owner is asked who it is, and the word can then be remembered as meaning them.
    if kind not in ("item", "material", "batch", "place", "business") and is_kin_word(name):
        raise ToolProblem("invalid", f"'{name.strip()}' is a relation word, not a name. Ask the owner who that is, save "
                          f"them by their name, and then remember that '{name.strip()}' means them (remember_vocabulary).")
    entity_id = str(await sc.conn.fetchval(
        "insert into entities (seller_id, kind, name, aliases, phone, attributes, created_by_event_id)"
        " values ($1, $2, $3, $4, $5, $6, $7) returning id",
        sc.seller_id, kind, name.strip(), aliases or [], phone, attributes or {}, sc.call_event_id))
    sc.touch(entity_id)
    await sc.directory(refresh=True)
    return entity_id


async def resolve_item(sc: SellerCtx, ref: str) -> dict[str, Any]:
    """A product, by id, name or alias, with its current price."""
    matches, how = await match_entities(sc, ref, kinds=["item"])
    if not matches:
        known = await sc.conn.fetch("select name from items where active order by name limit 30")
        listing = ", ".join(r["name"] for r in known) or "none saved yet"
        raise ToolProblem(
            "not_found",
            f"No product called '{ref}'. Products: {listing}. If it is new, ask its price and save it with set_item.")
    if len(matches) > 1:
        raise ToolProblem(
            "ambiguous", f"More than one product matches '{ref}'. Ask which one, then call again with the id.",
            candidates=[{"id": sid(m["id"]), "name": m["name"]} for m in matches])
    row = await sc.conn.fetchrow(
        "select i.id as item_id, i.entity_id, i.name, i.unit, i.active, app.price_at(i.id) as price_inr,"
        " i.photos, i.description from items i where i.entity_id = $1", matches[0]["id"])
    if row is None:
        raise ToolProblem("not_found", f"'{matches[0]['name']}' is not set up as a product. Save it with set_item.")
    item = dict(row)
    item["fuzzy"] = how == "fuzzy"
    return item


# ---------------------------------------------------------------------------
# set_item
# ---------------------------------------------------------------------------


class SetItemArgs(BaseModel):
    name: str = Field(description="Full product name including size, e.g. 'Mango pickle 500g'.")
    price_inr: float | None = Field(None, gt=0, description="Selling price for one unit, in rupees.")
    unit: str | None = Field(None, description="What one unit is: pc, kg, g, litre, plate, hour, month. "
                                                 "A new product without one is sold by the piece (pc).")
    aliases: list[str] = Field(default_factory=list, description="Other names the owner uses for it.")
    forget_aliases: list[str] = Field(default_factory=list, description="Other names to stop using for an existing product.")
    ref: str | None = Field(None, description="Id of an existing product to change or rename.")
    active: bool | None = Field(None, description="false to stop selling it, true to sell it again.")
    image: str | None = Field(None, description=(
        "A picture for it on the price list: 'photo' for the photo the owner sent with this message, "
        "or 'none' to take the picture off."))
    add_images: list[str] = Field(default_factory=list, max_length=6, description=(
        "More pictures for the product page, kept after the ones it has: 'photo' for the photo sent with this "
        "message, or stored photo ids. A product keeps up to six; the first is its cover."))
    remove_images: list[str] = Field(default_factory=list, max_length=6, description="Ids of pictures to take off.")
    description: str | None = Field(None, max_length=600, description=(
        "What customers read on the product page, in the owner's words: taste, ingredients, how long it keeps, "
        "how it is packed. An empty string takes it off."))
    hsn: str | None = Field(None, max_length=8, description="For GST invoices: the product's HSN or SAC code.")
    gst_rate: float | None = Field(None, description="For GST invoices: this product's GST rate in percent "
                                                     "(0, 0.25, 3, 5, 12, 18 or 28). Prices include it.")
    daily_capacity: float | None = Field(None, ge=0, description=(
        "How much of this product can be made or sold in a day, in its unit ('I can make 10 kg of Avakaya a day'). "
        "The shop page dates an order for the first day with room. 0 removes the limit."))
    lead_days: int | None = Field(None, ge=0, le=30, description=(
        "Days of notice this product needs ('Avakaya takes two days'). The shop page dates an order for it that far ahead. 0 removes it."))
    confidence: float = conf()


@planner("set_item", SetItemArgs)
async def plan_set_item(sc: SellerCtx, a: SetItemArgs) -> Plan:
    name = a.name.strip()
    if not name:
        raise ToolProblem("invalid", "A product name is needed.")
    reasons: list[str] = []
    target = None
    matches, how = await match_entities(sc, a.ref or name, kinds=["item"])
    if a.ref and len(matches) != 1:
        raise ToolProblem("not_found", f"No product with id '{a.ref}'.")
    if matches and (a.ref or how == "exact"):
        if len(matches) > 1:
            raise ToolProblem("ambiguous", f"More than one product is called '{name}'.",
                              candidates=[{"id": sid(m["id"]), "name": m["name"]} for m in matches])
        target = await resolve_item(sc, str(matches[0]["id"]))
    elif matches and how == "fuzzy":
        reasons.append(f"'{name}' is close to the existing product {matches[0]['name']}")

    price = money(a.price_inr) if a.price_inr is not None else None
    if target is None and price is None:
        raise ToolProblem("invalid", f"What is the price of {name}? A new product needs a price.")
    old_price = target["price_inr"] if target else None
    if old_price and price and price != old_price:
        change = abs(price - old_price) / old_price
        if change > Decimal("0.6"):
            reasons.append(f"the price moves from {inr(old_price)} to {inr(price)}, which is a big change")

    # A picture arrives as a stored file's id (the channel keeps the photo first) or the word
    # "none". The word "photo" means no photo came with the message after all.
    image = (a.image or "").strip() or None
    if image == "photo":
        raise ToolProblem("invalid", "No photo came with this message. Ask the owner to send the product's photo.")
    if image and image != "none":
        found = await sc.conn.fetchval("select id from files where id::text like $1 || '%'", clean_id(image))
        if not found:
            raise ToolProblem("not_found", "That photo is not stored here.")
        image = str(found)

    async def stored(ref: str) -> str:
        if ref.strip() == "photo":
            raise ToolProblem("invalid", "No photo came with this message. Ask the owner to send the product's photo.")
        found = await sc.conn.fetchval("select id from files where id::text like $1 || '%'", clean_id(ref))
        if not found:
            raise ToolProblem("not_found", "That photo is not stored here.")
        return str(found)

    adding = [await stored(r) for r in a.add_images if r.strip()]
    removing = [await stored(r) for r in a.remove_images if r.strip()]
    photos_now = [str(p) for p in (target.get("photos") or [])] if target else []
    if image == "none":
        photos = []
    else:
        photos = [p for p in photos_now if p not in removing]
        photos += [p for p in adding if p not in photos]
        if image:
            # `image` is the cover: one already kept moves to the front; a new one takes the old cover's place.
            rest = [p for p in photos if p != image]
            photos = [image] + (rest if image in photos or not photos_now else rest[1:] if rest and rest[0] == photos_now[0] else rest)
    if len(photos) > 6:
        raise ToolProblem("invalid", "A product keeps up to six pictures. Take one off first.")
    photos_changed = photos != photos_now
    description = None
    if a.description is not None:
        description = " ".join(a.description.split())[:600]
    description_changed = a.description is not None and description != ((target or {}).get("description") or "")

    attributes: dict[str, Any] = {}
    if a.hsn is not None:
        code = "".join(ch for ch in a.hsn if ch.isalnum())
        if not (4 <= len(code) <= 8):
            raise ToolProblem("invalid", "An HSN or SAC code is 4 to 8 digits.")
        attributes["hsn"] = code
    if a.gst_rate is not None:
        from ..gst import rate_of
        rate = rate_of(a.gst_rate)
        if rate is None:
            raise ToolProblem("invalid", "GST rates are 0, 0.25, 3, 5, 12, 18 or 28 percent.")
        attributes["gst_rate"] = str(rate)
    if a.daily_capacity is not None:
        attributes["daily_capacity"] = str(money(a.daily_capacity)) if a.daily_capacity > 0 else None
    if a.lead_days is not None:
        attributes["lead_days"] = a.lead_days if a.lead_days > 0 else None

    unit = norm_key(a.unit) if a.unit else None
    forget = [x.strip() for x in a.forget_aliases if x.strip()]
    if target:
        parts = []
        if fold(target["name"]) != fold(name):
            parts.append(f"rename to {name}")
        if unit and unit != target["unit"]:
            parts.append(f"sold per {unit} instead of per {target['unit']}")
        if price is not None and price != old_price:
            parts.append(f"price {inr(old_price) if old_price else 'not set'} to {inr(price)}")
        if a.active is not None and a.active != target["active"]:
            parts.append("sell again" if a.active else "stop selling")
        if a.aliases:
            parts.append("also called " + ", ".join(a.aliases))
        if forget:
            parts.append("no longer called " + ", ".join(forget))
        if image == "none":
            parts.append("take the pictures off")
        elif photos_changed:
            added, taken = len([p for p in photos if p not in photos_now]), len([p for p in photos_now if p not in photos])
            first = not photos_now and added
            said = (["picture for the price list" + (f" and {added - 1} more" if added > 1 else "")] if first else
                    [f"{added} more picture{'s' if added != 1 else ''}"] if added else []) + \
                   ([f"{taken} picture{'s' if taken != 1 else ''} off"] if taken else []) + \
                   (["a new cover picture"] if photos and photos_now and photos[0] != photos_now[0] and not added and not taken else [])
            parts.append(", ".join(said) or "pictures rearranged")
        if description_changed:
            parts.append("description taken off" if not description else "new description for customers")
        if attributes:
            said = []
            for k, v in attributes.items():
                if k == "daily_capacity":
                    said.append(f"up to {qty_str(v)} {unit or target['unit']} a day" if v else "no daily limit")
                elif k == "lead_days":
                    said.append(f"{v} day{'s' if v != 1 else ''}' notice" if v else "no notice needed")
                else:
                    said.append(f"{k.upper() if k == 'hsn' else 'GST'} {v}{'%' if k == 'gst_rate' else ''}")
            parts.append(", ".join(said))
        summary = f"Update product {target['name']}: " + ("; ".join(parts) if parts else "no change")
    else:
        summary = f"Add product {name} at {inr(price)} per {unit or 'pc'}"
        if a.aliases:
            summary += f" (also called {', '.join(a.aliases)})"
        if photos:
            summary += ", with its picture" if len(photos) == 1 else f", with {len(photos)} pictures"
        if description:
            summary += ", with a description"
    return Plan("set_item", "low", summary, {
        "entity_id": str(target["entity_id"]) if target else None,
        "item_id": str(target["item_id"]) if target else None,
        "name": name, "unit": unit or (target["unit"] if target else "pc"),
        "unit_changed": bool(target and unit and unit != target["unit"]),
        "aliases": [x.strip() for x in a.aliases if x.strip()], "forget_aliases": forget,
        "price": str(price) if price is not None else None,
        "old_price": str(old_price) if old_price is not None else None, "active": a.active,
        "image": image, "attributes": attributes,
        "photos": photos if photos_changed else None, "photos_before": photos_now,
        "description": description if description_changed else None, "description_changed": description_changed,
    }, reasons, on_record=[old_price] if old_price is not None else [])


@applier("set_item")
async def apply_set_item(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    created = d["entity_id"] is None
    also_called: list[str] = []
    if created:
        # The same thing in the owner's other languages, so "lemon pickle" and "nimbu ka achar"
        # find a product saved as "Nimmakaya pickle 500g". A word that is already the name of
        # another node is left out, so no product is shadowed by a synonym.
        aliases = list(d["aliases"])
        have = {fold(d["name"])} | {fold(a) for a in aliases}
        taken = {fold(e["name"]) for e in await sc.directory()}
        for word in translations(d["name"]):
            if fold(word) in have or fold(word) in taken:
                continue
            aliases.append(word)
            also_called.append(word)
            have.add(fold(word))
            if len(also_called) >= 6:
                break
        entity_id = await create_node(sc, "item", d["name"], aliases=aliases)
        item_id = str(await sc.conn.fetchval(
            "insert into items (seller_id, entity_id, name, unit, active) values ($1, $2, $3, $4, $5) returning id",
            sc.seller_id, entity_id, d["name"], d["unit"], d["active"] if d["active"] is not None else True))
        await ensure_edge(sc, sc.business_entity_id, "sells", entity_id)
    else:
        entity_id, item_id = d["entity_id"], d["item_id"]
        row = await sc.conn.fetchrow("select name, aliases from entities where id = $1", entity_id)
        aliases = list(row["aliases"] or [])
        for alias in ([row["name"]] if fold(row["name"]) != fold(d["name"]) else []) + d["aliases"]:
            if fold(alias) not in {fold(x) for x in aliases} and fold(alias) != fold(d["name"]):
                aliases.append(alias)
        dropped = {fold(x) for x in d.get("forget_aliases") or []}
        aliases = [x for x in aliases if fold(x) not in dropped]
        await sc.conn.execute("update entities set name = $2, aliases = $3 where id = $1", entity_id, d["name"], aliases)
        await sc.conn.execute(
            "update items set name = $2, active = coalesce($3, active),"
            " unit = case when $4 then $5 else unit end where id = $1",
            item_id, d["name"], d["active"], bool(d.get("unit_changed")), d["unit"])
        sc.touch(entity_id)
        await sc.directory(refresh=True)
    if d.get("attributes"):
        keep = {k: v for k, v in d["attributes"].items() if v is not None}
        drop = [k for k, v in d["attributes"].items() if v is None]
        await sc.conn.execute("update items set attributes = (attributes || $2::jsonb) - $3::text[] where id = $1", item_id, keep, drop)
    price_changed = False
    if d["price"] is not None and d["price"] != d["old_price"]:
        await sc.conn.execute(
            "update item_prices set effective_to = now() where item_id = $1 and effective_to is null", item_id)
        await sc.conn.execute(
            "insert into item_prices (seller_id, item_id, price_inr, source_event_id) values ($1, $2, $3, $4)",
            sc.seller_id, item_id, D(d["price"]), sc.call_event_id)
        price_changed = True
    has_image = None
    if d.get("photos") is not None:
        # The ordered list of pictures; the first is the cover, kept in image_file_id too.
        photos = list(d["photos"])
        await sc.conn.execute("update items set photos = $2::uuid[], image_file_id = $3 where id = $1",
                              item_id, photos, photos[0] if photos else None)
        for gone in [p for p in d.get("photos_before") or [] if p not in photos]:
            await forget_if_unused(sc, gone)
        has_image = bool(photos)
    if d.get("description_changed"):
        await sc.conn.execute("update items set description = $2 where id = $1", item_id, d.get("description") or None)
    queue_embed(sc, [entity_id])
    return {"product": {"id": sid(entity_id), "name": d["name"], "unit": d["unit"],
                        "price_inr": d["price"] or d["old_price"],
                        **({"has_picture": has_image} if has_image is not None else {}),
                        **({"also_called": also_called} if also_called else {})},
            "created": created, "price_changed": price_changed}


@tool(
    "set_item", model=SetItemArgs, kind="write",
    description="""Add a product the business sells, or change its price, name or other names. Each
    size is its own product ('Mango pickle 250g', 'Mango pickle 500g'). A price change starts now;
    orders already taken keep the price they were taken at.""",
)
async def set_item(sc: SellerCtx, a: SetItemArgs) -> dict[str, Any]:
    return await submit(sc, await plan_set_item(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# set_recipe
# ---------------------------------------------------------------------------


class RecipeLineArg(BaseModel):
    material: str = Field(description="Raw material name or id.")
    qty: float = Field(gt=0)
    unit: str = Field(description="kg, g, litre, ml, pc...")


class SetRecipeArgs(BaseModel):
    item: str = Field(description="Product name or id.")
    yield_qty: float = Field(1, gt=0, description="How many units of the product this recipe makes.")
    materials: list[RecipeLineArg] = Field(min_length=1)
    notes: str | None = None
    confidence: float = conf()


@planner("set_recipe", SetRecipeArgs)
async def plan_set_recipe(sc: SellerCtx, a: SetRecipeArgs) -> Plan:
    item = await resolve_item(sc, a.item)
    lines = []
    for m in a.materials:
        found, _ = await pick_entity(sc, m.material, kinds=["material"], what="raw material", required=False)
        lines.append({"material_id": str(found["id"]) if found else None,
                      "name": found["name"] if found else m.material.strip(),
                      "qty": str(D(m.qty)), "unit": norm_key(m.unit) or "kg"})
    described = ", ".join(f"{qty_str(x['qty'])} {x['unit']} {x['name']}" for x in lines)
    summary = f"Recipe for {qty_str(a.yield_qty)} {item['unit']} of {item['name']}: {described}"
    new = [x["name"] for x in lines if x["material_id"] is None]
    notes = [f"New raw material: {', '.join(new)}."] if new else []
    return Plan("set_recipe", "low", summary, {
        "item_id": str(item["item_id"]), "item_entity_id": str(item["entity_id"]), "item_name": item["name"],
        "yield_qty": str(D(a.yield_qty)), "lines": lines, "notes": a.notes}, notes=notes)


@applier("set_recipe")
async def apply_set_recipe(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    await sc.conn.execute(
        "update recipes set effective_to = now() where item_id = $1 and effective_to is null", d["item_id"])
    recipe_id = await sc.conn.fetchval(
        "insert into recipes (seller_id, item_id, yield_qty, notes) values ($1, $2, $3, $4) returning id",
        sc.seller_id, d["item_id"], D(d["yield_qty"]), d["notes"])
    touched = [d["item_entity_id"]]
    for line in d["lines"]:
        material_id = line["material_id"] or await create_node(sc, "material", line["name"])
        await sc.conn.execute(
            "insert into recipe_lines (seller_id, recipe_id, material_entity_id, qty, unit) values ($1, $2, $3, $4, $5)",
            sc.seller_id, recipe_id, material_id, D(line["qty"]), line["unit"])
        await ensure_edge(sc, d["item_entity_id"], "made_from", material_id,
                          {"qty": qty_str(line["qty"]), "unit": line["unit"], "per": qty_str(d["yield_qty"])})
        touched.append(material_id)
    queue_embed(sc, touched)
    return {"recipe": {"product": d["item_name"], "materials": len(d["lines"])}}


@tool(
    "set_recipe", model=SetRecipeArgs, kind="write",
    description="""Save what goes into a product: how much of each raw material makes how many units.
    This is what lets the assistant work out how much raw material to buy for this week's orders. A new
    recipe replaces the old one.""",
)
async def set_recipe(sc: SellerCtx, a: SetRecipeArgs) -> dict[str, Any]:
    return await submit(sc, await plan_set_recipe(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------


class OrderLineArg(BaseModel):
    item: str = Field(description="Product name, alias or id.")
    qty: float = Field(gt=0)
    unit_price_inr: float | None = Field(
        None, gt=0, description="Only when the owner quoted a special price for this order. Otherwise leave empty.")


class RecordOrderArgs(BaseModel):
    customer: str = Field(description="Customer name or id.")
    lines: list[OrderLineArg] = Field(min_length=1)
    due: str | None = Field(None, description="When it is needed, in the owner's words or a date: tomorrow, "
                                              "sunday, 2026-11-09.")
    notes: str | None = None
    discount_inr: float = Field(0, ge=0)
    delivery_inr: float = Field(0, ge=0, description="Delivery or courier charge added to the bill.")
    customer_phone: str | None = None
    confidence: float = conf()


async def price_lines(sc: SellerCtx, lines: list[OrderLineArg]) -> tuple[list[dict[str, Any]], list[str]]:
    """Resolve each line to a product and a price. Arithmetic happens here."""
    resolved: dict[str, dict[str, Any]] = {}
    reasons: list[str] = []
    for line in lines:
        item = await resolve_item(sc, line.item)
        if item["fuzzy"]:
            reasons.append(f"I took '{line.item}' to mean {item['name']}")
        if not item["active"]:
            reasons.append(f"{item['name']} is marked as no longer sold")
        list_price = item["price_inr"]
        if line.unit_price_inr is not None:
            price = money(line.unit_price_inr)
            if list_price is None or price != list_price:
                usual = inr(list_price) if list_price is not None else "no saved price"
                reasons.append(f"{item['name']} at {inr(price)} instead of the usual {usual}")
        elif list_price is None:
            raise ToolProblem("invalid", f"{item['name']} has no price yet. Ask the price and save it with set_item.")
        else:
            price = list_price
        qty = D(line.qty)
        key = f"{item['item_id']}@{price}"
        if key in resolved:
            qty += D(resolved[key]["qty"])
        if qty > D(sc.app.settings.large_qty):
            reasons.append(f"{qty_str(qty)} x {item['name']} is a large quantity")
        resolved[key] = {
            "item_id": str(item["item_id"]), "entity_id": str(item["entity_id"]), "name": item["name"],
            "qty": str(qty), "unit": item["unit"], "unit_price": str(price), "line_total": str(money(qty * price)),
            "list_price": str(list_price) if list_price is not None else None,
        }
    return list(resolved.values()), reasons


async def parse_due(sc: SellerCtx, text: str | None, reasons: list[str]) -> datetime | None:
    if not text:
        return None
    try:
        due, _ = parse_when(text, sc.now, default_hour=18)
    except WhenError as e:
        raise ToolProblem("invalid", str(e)) from e
    if due.date() < sc.now.date():
        reasons.append(f"{human(due, sc.now, with_time=False)} is in the past")
    closed = await sc.conn.fetchrow(
        "select status, note from calendar_days where day = $1 and status = 'closed'", due.date())
    if closed:
        reasons.append(f"{human(due, sc.now, with_time=False)} is marked closed" +
                       (f" ({closed['note']})" if closed["note"] else ""))
    return due


def describe_lines(lines: list[dict[str, Any]]) -> str:
    return ", ".join(f"{qty_str(x['qty'])} x {x['name']}" for x in lines)


@planner("record_order", RecordOrderArgs)
async def plan_record_order(sc: SellerCtx, a: RecordOrderArgs) -> Plan:
    reasons: list[str] = []
    notes: list[str] = []
    customer, assumption = await pick_entity(
        sc, a.customer, exclude=(*NOT_A_PARTY, "business"), what="customer", required=False)
    if assumption:
        reasons.append(assumption.rstrip("."))
    if customer is not None:
        ask, _ = await check_choice(sc, customer, pending_breaks_tie=False)
        if ask:
            reasons.append(ask)
    lines, line_reasons = await price_lines(sc, a.lines)
    reasons += line_reasons
    due = await parse_due(sc, a.due, reasons)
    subtotal = sum((D(x["line_total"]) for x in lines), Decimal(0))
    discount, delivery = money(a.discount_inr), money(a.delivery_inr)
    if discount > subtotal:
        raise ToolProblem("invalid", f"The discount {inr(discount)} is more than the order value {inr(subtotal)}.")
    total = subtotal - discount + delivery
    name = customer["name"] if customer else a.customer.strip()
    if customer is None:
        notes.append(f"{name} is a new customer, added now.")
    summary = f"Order for {name}: {describe_lines(lines)} = {inr(subtotal)}"
    if discount:
        summary += f", discount {inr(discount)}"
    if delivery:
        summary += f", delivery {inr(delivery)}"
    if discount or delivery:
        summary += f", total {inr(total)}"
    if due:
        summary += f", due {human(due, sc.now, with_time=False)}"
    return Plan("record_order", "money", summary, {
        "customer_id": str(customer["id"]) if customer else None, "customer_name": name,
        "customer_phone": norm_phone(a.customer_phone), "lines": lines,
        "due_at": due.isoformat() if due else None, "notes": a.notes,
        "discount": str(discount), "delivery": str(delivery), "total": str(total),
    }, reasons, notes, on_record=[line["list_price"] for line in lines if line.get("list_price")])


async def bump_buys(sc: SellerCtx, customer_id: str, item_entity_id: str, qty: str) -> None:
    row = await sc.conn.fetchrow(
        "select attributes from edges where from_entity_id = $1 and relation = 'buys' and to_entity_id = $2"
        " and valid_to is null", customer_id, item_entity_id)
    times = int((row["attributes"] or {}).get("times", 0)) + 1 if row else 1
    await ensure_edge(sc, customer_id, "buys", item_entity_id,
                      {"times": times, "last_qty": qty_str(qty), "last_on": sc.now.date().isoformat()})


@applier("record_order")
async def apply_record_order(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    customer_id = d["customer_id"] or await create_node(
        sc, "person", d["customer_name"], {"role": "customer"}, d["customer_phone"])
    if d["customer_id"] and d["customer_phone"]:
        await sc.conn.execute("update entities set phone = coalesce(phone, $2) where id = $1",
                              customer_id, d["customer_phone"])
    due = datetime.fromisoformat(d["due_at"]) if d["due_at"] else None
    order = await sc.conn.fetchrow(
        "insert into orders (seller_id, customer_entity_id, due_at, notes, discount_inr, delivery_inr,"
        " source_event_id, attributes) values ($1, $2, $3, $4, $5, $6, $7, $8) returning id, order_no",
        sc.seller_id, customer_id, due, d["notes"], D(d["discount"]), D(d["delivery"]), sc.call_event_id,
        d.get("attributes") or {})
    for line in d["lines"]:
        await sc.conn.execute(
            "insert into order_lines (seller_id, order_id, item_id, description, qty, unit, unit_price_inr)"
            " values ($1, $2, $3, $4, $5, $6, $7)",
            sc.seller_id, order["id"], line["item_id"], line["name"], D(line["qty"]), line["unit"],
            D(line["unit_price"]))
        await bump_buys(sc, customer_id, line["entity_id"], line["qty"])
    total = await sc.conn.fetchval("select total_inr from orders where id = $1", order["id"])
    if total != D(d["total"]):
        raise ToolProblem("error", f"Total check failed: planned {d['total']}, database computed {total}.")
    await link_to_business(sc, customer_id, "customer")
    used = await use_advances(sc, customer_id, order["id"], total)
    sc.touch(customer_id)
    queue_embed(sc, [customer_id])
    out: dict[str, Any] = {"order": {
        "number": f"#{order['order_no']}", "customer": d["customer_name"], "total_inr": total,
        "due": human(due, sc.now, with_time=False) if due else None, "status": "received"}}
    if used:
        out["order"]["advance_used_inr"], out["order"]["balance_inr"] = used, total - used
        out["notes"] = [f"{inr(used)} that {d['customer_name']} had paid in advance is set against this order, "
                        f"so {inr(total - used)} is left to collect."]
    # One step ahead, worked out here and not by the model: did this customer already owe money?
    # An owner taking the order at the counter wants to hear that now, while the customer is there.
    owes_now = await sc.conn.fetchval(
        "select pending_inr from pending_by_person where entity_id = $1", customer_id) or D(0)
    owed_before = owes_now - (total - used)
    if owed_before > 0:
        out["customer_owes"] = {"before_this_order_inr": owed_before, "now_inr": owes_now}
        out.setdefault("notes", []).append(
            f"{d['customer_name']} already owed {inr(owed_before)} before this order. With it, "
            f"{inr(owes_now)} is to come from them. Tell the owner, and offer a reminder to collect it.")
    # The order will eat into stock. Reminders that rest on that stock move now, not when the
    # owner remembers to record the stock going out.
    moved = await commit_materials(sc, order["id"], order["order_no"])
    if moved:
        out["moved"] = moved
    return out


async def commit_materials(sc: SellerCtx, order_id: Any, order_no: int) -> list[dict[str, Any]]:
    """What this order's lines need by their recipes, taken out of the time the stock-based
    reminders had left. Returns the reminders that moved."""
    from . import time_tools                # imported here: time_tools itself imports this module
    needs = await sc.conn.fetch(
        "select rl.material_entity_id, e.name, rl.unit, sum(rl.qty / r.yield_qty * ol.qty) as needed from order_lines ol"
        " join recipes r on r.item_id = ol.item_id and r.effective_to is null join recipe_lines rl on rl.recipe_id = r.id"
        " join entities e on e.id = rl.material_entity_id where ol.order_id = $1 group by 1, 2, 3", order_id)
    moves: list[dict[str, Any]] = []
    for n in needs:
        needed = D(n["needed"])
        if needed <= 0:
            continue
        moves += await time_tools.plan_rework_stock(
            sc, str(n["material_entity_id"]), n["name"], n["unit"], added=-needed,
            why=f"order #{order_no} needs {qty_str(needed)} {n['unit']} of {n['name']}")
    return await time_tools.apply_rework(sc, moves) if moves else []


async def use_advances(sc: SellerCtx, customer_id: Any, order_id: Any, total: Decimal) -> Decimal:
    """Set this customer's waiting advances against a new order. Returns how much was used."""
    left = total
    for row in await sc.conn.fetch(
            "select id, amount_inr from ledger where voided_at is null and direction = 'in' and order_id is null"
            " and category = 'advance' and counterparty_entity_id = $1 order by occurred_at, created_at", customer_id):
        if left <= 0:
            break
        if row["amount_inr"] <= left:
            await sc.conn.execute("update ledger set order_id = $2 where id = $1", row["id"], order_id)
            left -= row["amount_inr"]
        else:
            # Part of this advance covers the order. The rest stays waiting for the next one.
            await sc.conn.execute("update ledger set amount_inr = amount_inr - $2 where id = $1", row["id"], left)
            await sc.conn.execute(
                "insert into ledger (seller_id, direction, amount_inr, counterparty_entity_id, order_id, category,"
                " method, occurred_at, note, attributes, source_event_id)"
                " select seller_id, direction, $2, counterparty_entity_id, $3, category, method, occurred_at, note,"
                " attributes || jsonb_build_object('split_from', id::text), source_event_id from ledger where id = $1",
                row["id"], left, order_id)
            left = Decimal(0)
    return total - left


@tool(
    "record_order", model=RecordOrderArgs, kind="write",
    description="""Save a new order: who, which products, how many, and when it is needed. Prices and
    totals are computed from the saved product prices; give unit_price_inr only when the owner quoted
    a special price. A customer not seen before is added automatically.""",
)
async def record_order(sc: SellerCtx, a: RecordOrderArgs) -> dict[str, Any]:
    return await submit(sc, await plan_record_order(sc, a), a.confidence, a)


class SetQtyArg(BaseModel):
    item: str = Field(description="Product name, alias or id.")
    qty: float = Field(ge=0, description="The new quantity. 0 removes the product from the order.")


class UpdateOrderArgs(BaseModel):
    order: str | None = Field(None, description="Order number, e.g. #12.")
    customer: str | None = Field(None, description="When no number is known: the customer, if they have one open order.")
    status: str | None = Field(None, description="received, confirmed, in_production, packed, shipped, delivered, "
                                                 "cancelled, or the seller's own stage name.")
    due: str | None = Field(None, description="New date it is needed.")
    add_lines: list[OrderLineArg] = Field(default_factory=list, description="Products to add to the order.")
    set_quantities: list[SetQtyArg] = Field(default_factory=list, description="Change how many of a product; 0 removes it.")
    discount_inr: float | None = Field(None, ge=0)
    delivery_inr: float | None = Field(None, ge=0)
    notes: str | None = None
    confidence: float = conf()


@planner("update_order", UpdateOrderArgs)
async def plan_update_order(sc: SellerCtx, a: UpdateOrderArgs) -> Plan:
    reasons: list[str] = []
    customer_id = None
    if not a.order and a.customer:
        customer, assumption = await pick_entity(sc, a.customer, exclude=(*NOT_A_PARTY, "business"), what="customer")
        customer_id = customer["id"]
        if assumption:
            reasons.append(assumption.rstrip("."))
        ask, _ = await check_choice(sc, customer, pending_breaks_tie=False)
        if ask:
            reasons.append(ask)
    order = await pick_order(sc, a.order, customer_id)
    label = f"Order #{order['order_no']}" + (f" ({order['customer_name']})" if order["customer_name"] else "")
    changes: list[str] = []
    risk = "low"

    status = None
    if a.status:
        key = norm_key(a.status)
        if key in ("paid", "payment_received", "payment_done"):
            raise ToolProblem("invalid", "Payment is not an order status. Record it with record_money.")
        status = STATUS_WORDS.get(key, key)
        if status != order["status"]:
            changes.append(f"status {order['status']} to {status}")
            if status == "cancelled":
                risk = "destructive"

    existing = [dict(r) for r in await sc.conn.fetch(
        "select ol.id, ol.item_id, ol.description, ol.qty, ol.unit, ol.unit_price_inr, i.entity_id"
        " from order_lines ol left join items i on i.id = ol.item_id where ol.order_id = $1 order by ol.id",
        order["id"])]
    by_item = {str(x["item_id"]): x for x in existing if x["item_id"]}
    ops: list[dict[str, Any]] = []
    for change in a.set_quantities:
        item = await resolve_item(sc, change.item)
        line = by_item.get(str(item["item_id"]))
        qty = D(change.qty)
        if line is None:
            if qty == 0:
                continue
            if item["price_inr"] is None:
                raise ToolProblem("invalid", f"{item['name']} has no price yet. Save it with set_item.")
            ops.append({"op": "add", "item_id": str(item["item_id"]), "entity_id": str(item["entity_id"]),
                        "name": item["name"], "qty": str(qty), "unit": item["unit"],
                        "unit_price": str(item["price_inr"])})
            changes.append(f"add {qty_str(qty)} x {item['name']}")
        elif qty == 0:
            ops.append({"op": "remove", "line_id": str(line["id"])})
            changes.append(f"remove {line['description']}")
        elif qty != line["qty"]:
            ops.append({"op": "qty", "line_id": str(line["id"]), "qty": str(qty)})
            changes.append(f"{line['description']} {qty_str(line['qty'])} to {qty_str(qty)}")
    if a.add_lines:
        added, add_reasons = await price_lines(sc, a.add_lines)
        reasons += add_reasons
        for new in added:
            line = by_item.get(new["item_id"])
            if line is not None and D(new["unit_price"]) == line["unit_price_inr"]:
                total_qty = line["qty"] + D(new["qty"])
                ops.append({"op": "qty", "line_id": str(line["id"]), "qty": str(total_qty)})
                changes.append(f"{line['description']} {qty_str(line['qty'])} to {qty_str(total_qty)}")
            else:
                ops.append({"op": "add", **new})
                changes.append(f"add {qty_str(new['qty'])} x {new['name']}")
    # A quantity that would be questioned on a new order is questioned here too, however it got there.
    large = D(sc.app.settings.large_qty)
    for op in ops:
        if op["op"] in ("qty", "add") and D(op["qty"]) > large:
            if not any("large quantity" in reason for reason in reasons):
                reasons.append(f"{qty_str(D(op['qty']))} is a large quantity")

    # Recompute the bill the way the database will, to show the owner before and after.
    lines_after: dict[str, Decimal] = {str(x["id"]): x["qty"] * x["unit_price_inr"] for x in existing}
    for op in ops:
        if op["op"] == "remove":
            lines_after.pop(op["line_id"], None)
        elif op["op"] == "qty":
            price = next(x["unit_price_inr"] for x in existing if str(x["id"]) == op["line_id"])
            lines_after[op["line_id"]] = D(op["qty"]) * price
        else:
            lines_after[f"new{len(lines_after)}"] = D(op["qty"]) * D(op["unit_price"])
    if ops and not lines_after:
        raise ToolProblem("invalid", "That would leave the order empty. Cancel the order instead.")
    discount = money(a.discount_inr) if a.discount_inr is not None else order["discount_inr"]
    delivery = money(a.delivery_inr) if a.delivery_inr is not None else order["delivery_inr"]
    if discount != order["discount_inr"]:
        changes.append(f"discount {inr(order['discount_inr'])} to {inr(discount)}")
    if delivery != order["delivery_inr"]:
        changes.append(f"delivery {inr(order['delivery_inr'])} to {inr(delivery)}")
    new_total = sum((money(v) for v in lines_after.values()), Decimal(0)) - discount + delivery
    money_changed = bool(ops) or discount != order["discount_inr"] or delivery != order["delivery_inr"]
    if money_changed:
        if risk == "low":
            risk = "money"
        if order["status"] in ("delivered", "cancelled"):
            reasons.append(f"the order is already {order['status']}")
        if new_total != order["total_inr"]:
            changes.append(f"total {inr(order['total_inr'])} to {inr(new_total)}")
        if new_total < 0:
            raise ToolProblem("invalid", "The discount is more than the order value.")

    due = await parse_due(sc, a.due, reasons) if a.due else None
    if due:
        changes.append(f"due {human(due, sc.now, with_time=False)}")
    if a.notes:
        changes.append("note updated")
    if not changes:
        raise ToolProblem("invalid", f"{label} already looks like that. Nothing to change.")
    return Plan("update_order", risk, f"{label}: " + "; ".join(changes), {
        "order_id": str(order["id"]), "order_no": order["order_no"], "customer_id": str(order["customer_entity_id"])
        if order["customer_entity_id"] else None, "status": status if status != order["status"] else None,
        "ops": ops, "discount": str(discount), "delivery": str(delivery),
        "due_at": due.isoformat() if due else None, "notes": a.notes, "expected_total": str(new_total),
    }, reasons)


@applier("update_order")
async def apply_update_order(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    c = sc.conn
    for op in d["ops"]:
        if op["op"] == "remove":
            await c.execute("delete from order_lines where id = $1", op["line_id"])
        elif op["op"] == "qty":
            await c.execute("update order_lines set qty = $2 where id = $1", op["line_id"], D(op["qty"]))
        else:
            await c.execute(
                "insert into order_lines (seller_id, order_id, item_id, description, qty, unit, unit_price_inr)"
                " values ($1, $2, $3, $4, $5, $6, $7)",
                sc.seller_id, d["order_id"], op["item_id"], op["name"], D(op["qty"]), op["unit"], D(op["unit_price"]))
            if d["customer_id"]:
                await bump_buys(sc, d["customer_id"], op["entity_id"], op["qty"])
    await c.execute(
        "update orders set status = coalesce($2, status), discount_inr = $3, delivery_inr = $4,"
        " due_at = coalesce($5, due_at), notes = coalesce($6, notes) where id = $1",
        d["order_id"], d["status"], D(d["discount"]), D(d["delivery"]),
        datetime.fromisoformat(d["due_at"]) if d["due_at"] else None, d["notes"])
    row = await c.fetchrow(
        "select o.status, o.total_inr, coalesce(b.balance_inr, 0) as balance_inr from orders o"
        " left join order_balances b on b.order_id = o.id where o.id = $1", d["order_id"])
    if row["total_inr"] != D(d["expected_total"]):
        raise ToolProblem("error", f"Total check failed: planned {d['expected_total']}, database computed {row['total_inr']}.")
    if d["customer_id"]:
        sc.touch(d["customer_id"])
    out: dict[str, Any] = {"order": {"number": f"#{d['order_no']}", "status": row["status"], "total_inr": row["total_inr"],
                                     "balance_inr": row["balance_inr"]}}
    if d["status"]:
        # An order from the shop page: the customer is told where it stands, by the owner, with one tap.
        from .page_tools import page_order_share
        share = await page_order_share(sc, d["order_id"], d["status"])
        if share:
            out["share"] = share
            out["says"] = f"A WhatsApp message for {share['to'] or 'the customer'} is ready: order {share['order']} {share['status'].replace('_', ' ')}."
    return out


@tool(
    "update_order", model=UpdateOrderArgs, kind="write",
    description="""Change an existing order: move it to the next stage (confirmed, in_production, packed,
    shipped, delivered), cancel it, change quantities, add products, change the date, discount or
    delivery charge. Find the order by its number, or by customer when they have exactly one open
    order. Payments are not a status: record them with record_money.""",
)
async def update_order(sc: SellerCtx, a: UpdateOrderArgs) -> dict[str, Any]:
    return await submit(sc, await plan_update_order(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# Money
# ---------------------------------------------------------------------------


class RecordMoneyArgs(BaseModel):
    direction: Literal["in", "out"] = Field(description=(
        "out = the owner paid or spent it: a bill, a purchase, rent, salary, anything they gave "
        "(nenu ichanu, kattanu, konnanu; maine diya, bhara, kharida). "
        "in = someone paid the owner (ichindi, ichadu, vachindi; diya, de diye, mila). "
        "Read who did the paying from the verb, not from the amount."))
    amount_inr: float = Field(gt=0)
    counterparty: str | None = Field(None, description="Who paid, or who was paid. Name or id.")
    order: str | None = Field(None, description="Order number, only if the owner named one.")
    category: str | None = Field(None, description="One short word for what the money was for. Any word works: payment, advance, refund, "
                                                    "purchase, salary, rent, electricity, transport, repairs. Use the "
                                                    "owner's own word when unsure; expense when nothing is known.")
    method: str | None = Field(None, description="upi, cash, bank, cod.")
    note: str | None = None
    occurred: str | None = Field(None, description="When it happened, if not now: yesterday, 2026-11-01.")
    counterparty_kind: str | None = Field(None, description="If the counterparty is new: person, shop... and it is created.")
    confidence: float = conf()


# The heads the books are kept under. Money out lands in one of these whatever word the owner or
# the model used, so a month's "where did it go" adds up the same way every time. Money in keeps
# payment / advance / refund as before.
EXPENSE_HEADS = {
    "raw_material": ("raw_material", "material", "purchase", "stock", "sarukulu", "saman", "maal", "kacha", "mandi",
                     "vegetables", "kuragayalu", "sabzi", "ration", "rice", "biyyam", "oil", "cloth", "fabric", "thread"),
    "rent": ("rent", "kiraya", "kirayi", "adde", "lease"),
    "salary": ("salary", "wages", "wage", "jeetham", "jeetam", "tankha", "pagar", "staff", "helper", "labour", "labor"),
    "gas": ("gas", "cylinder", "lpg"),
    "electricity": ("electricity", "current", "power", "bijli", "karentu", "eb"),
    "transport": ("transport", "auto", "petrol", "diesel", "delivery", "courier", "travel", "bus", "porter", "fuel"),
    "packing": ("packing", "packaging", "jars", "boxes", "covers", "bottles", "labels", "dabba"),
    "phone": ("phone", "recharge", "internet", "wifi", "data", "mobile"),
    "repairs": ("repair", "repairs", "service", "maintenance", "mechanic", "plumber"),
    "refund": ("refund", "return", "vapas"),
    "tax": ("tax", "gst", "licence", "license", "fee", "fees"),
}


FOLDED_CUES = {head: {fold(c) for c in cues} for head, cues in EXPENSE_HEADS.items()}


def expense_head(*words: str | None) -> str:
    """The head an expense belongs under, from the model's word, the note and who was paid.
    Words are compared the way names are matched, so spellings like kiraya / kiraayi both land."""
    tokens = {fold(part) for w in words if w for part in str(w).replace("_", " ").split()}
    for head, cues in FOLDED_CUES.items():
        if tokens & cues:
            return head
    return "other"


@planner("record_money", RecordMoneyArgs)
async def plan_record_money(sc: SellerCtx, a: RecordMoneyArgs) -> Plan:
    reasons: list[str] = []
    notes: list[str] = []
    amount = money(a.amount_inr)
    incoming = a.direction == "in"
    # Money in keeps the word it came with (payment, advance, sale...). Money out is booked under
    # one of the fixed heads, whatever it was called.
    category = (norm_key(a.category or "") or "payment") if incoming else expense_head(a.category, a.note, a.counterparty)

    party, new_party = None, None
    if a.counterparty:
        party, assumption = await pick_entity(
            sc, a.counterparty, exclude=(*NOT_A_PARTY, "business"), what="person",
            prefer_pending=incoming, required=False)
        if assumption:
            reasons.append(assumption.rstrip("."))
        if party is not None:
            ask, said = await check_choice(sc, party, pending_breaks_tie=incoming)
            if ask:
                reasons.append(ask)
            if said:
                notes.append(said)
        if party is None:
            kind = norm_key(a.counterparty_kind or "person")
            role = "supplier" if not incoming and category == "raw_material" else None
            if kind in ROLE_KINDS:
                role, kind = kind, "person"
            new_party = {"name": a.counterparty.strip(), "kind": kind, "role": role}
            if incoming:
                reasons.append(f"{new_party['name']} is not someone I know yet")
            else:
                notes.append(f"{new_party['name']} is new, added now.")

    try:
        occurred = parse_when(a.occurred, sc.now)[0] if a.occurred else sc.now
    except WhenError as e:
        raise ToolProblem("invalid", str(e)) from e
    if occurred > sc.now and a.occurred:
        reasons.append("that date is in the future")
    if not a.occurred or occurred.date() == sc.now.date():
        occurred = sc.now

    if not incoming:
        _, _, stock_costs = await paid_in_this_message(sc)
        if stock_costs and amount == stock_costs:
            raise ToolProblem("invalid", f"The stock purchases in this message already record {inr(stock_costs)} "
                              "as paid. Recording it again would count the same money twice. Leave this out.")
        if stock_costs and amount > stock_costs:
            reasons.append(f"{inr(stock_costs)} of this is already recorded through the stock purchases in this "
                           "message, so saving all of it would count that part twice")
    if incoming and party is None and new_party is None and not a.order and category in ("payment", "advance"):
        # A payment has a payer. Money in from nobody is more often a bill the owner paid, misread.
        reasons.append("this is money coming in, but I do not know who paid it")

    allocations: list[dict[str, Any]] = []
    remaining = amount
    paid_off: list[str] = []
    if a.order:
        order = await pick_order(sc, a.order)
        if party and order["customer_entity_id"] and str(order["customer_entity_id"]) != str(party["id"]):
            reasons.append(f"order #{order['order_no']} belongs to {order['customer_name']}, not {party['name']}")
        if party is None and new_party is None and order["customer_entity_id"]:
            matches, _ = await match_entities(sc, str(order["customer_entity_id"]))
            party = matches[0] if matches else None
        take = min(remaining, max(order["balance_inr"], Decimal(0))) if incoming else remaining
        if incoming and take < remaining:
            reasons.append(f"order #{order['order_no']} has only {inr(order['balance_inr'])} pending")
        allocations.append({"order_id": str(order["id"]), "order_no": order["order_no"], "amount": str(take)})
        if incoming and take and take == order["balance_inr"]:
            paid_off.append(f"#{order['order_no']}")
        remaining -= take
    elif incoming and party is not None and category in ("payment", "advance"):
        open_orders = await sc.conn.fetch(
            "select b.order_id, o.order_no, b.balance_inr from order_balances b join orders o on o.id = b.order_id"
            " where b.customer_entity_id = $1 and b.balance_inr > 0 order by o.placed_at", party["id"])
        pending = sum((r["balance_inr"] for r in open_orders), Decimal(0))
        for r in open_orders:  # oldest order first
            if remaining <= 0:
                break
            take = min(remaining, r["balance_inr"])
            allocations.append({"order_id": str(r["order_id"]), "order_no": r["order_no"], "amount": str(take)})
            if take == r["balance_inr"]:
                paid_off.append(f"#{r['order_no']}")
            remaining -= take
        if not open_orders:
            reasons.append(f"{party['name']} has nothing pending, so this would be saved as an advance")
        elif remaining > 0:
            reasons.append(f"{inr(amount)} is more than the {inr(pending)} pending; the extra {inr(remaining)} "
                           "would be saved as an advance")

    who = party["name"] if party else (new_party["name"] if new_party else None)
    if incoming:
        summary = f"Received {inr(amount)}" + (f" from {who}" if who else "")
    else:
        summary = f"Paid {inr(amount)}" + (f" to {who}" if who else "") + f" ({category.replace('_', ' ')})"
    if a.method:
        summary += f" by {a.method}"
    if allocations:
        summary += " for order " + ", ".join(f"#{x['order_no']}" for x in allocations)
    if paid_off:
        summary += f"; {', '.join(paid_off)} fully paid"
    if occurred.date() != sc.now.date():
        summary += f", on {human(occurred, sc.now, with_time=False)}"
    return Plan("record_money", "money", summary, {
        "direction": a.direction, "amount": str(amount), "party_id": str(party["id"]) if party else None,
        "party_name": who, "new_party": new_party, "allocations": allocations, "unallocated": str(remaining),
        "category": category, "method": norm_key(a.method or "") or None, "note": a.note,
        "occurred_at": occurred.isoformat(),
    }, reasons, notes)


@applier("record_money")
async def apply_record_money(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    c = sc.conn
    party_id = d["party_id"]
    if party_id is None and d["new_party"]:
        attrs = {"role": d["new_party"]["role"]} if d["new_party"].get("role") else {}
        party_id = await create_node(sc, d["new_party"]["kind"], d["new_party"]["name"], attrs)
        if d["new_party"]["kind"] == "person":
            await link_to_business(sc, party_id, d["new_party"].get("role"))
    occurred = datetime.fromisoformat(d["occurred_at"])
    rows = [(x["order_id"], D(x["amount"])) for x in d["allocations"] if D(x["amount"]) > 0]
    if D(d["unallocated"]) > 0 or not rows:
        rows.append((None, D(d["unallocated"]) if rows else D(d["amount"])))
    for order_id, amount in rows:
        await c.execute(
            "insert into ledger (seller_id, direction, amount_inr, counterparty_entity_id, order_id, category,"
            " method, occurred_at, note, source_event_id) values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
            sc.seller_id, d["direction"], amount, party_id, order_id,
            # Money in that is not against an order is an advance, whatever it was called.
            "advance" if d["direction"] == "in" and order_id is None and d["category"] == "payment" else d["category"],
            d["method"], occurred, d["note"], sc.call_event_id)
    result: dict[str, Any] = {"recorded": {"direction": d["direction"], "amount_inr": d["amount"], "with": d["party_name"]}}
    if party_id:
        sc.touch(party_id)
        if d["direction"] == "in":
            pending = await c.fetchval(
                "select coalesce(sum(balance_inr), 0) from order_balances where customer_entity_id = $1"
                " and balance_inr > 0", party_id)
            result["still_pending_inr"] = pending
            if pending == 0:
                closed = await c.fetch(
                    "update commitments set status = 'done', completed_event_id = $2 where status in"
                    " ('open', 'snoozed') and kind = 'collect' and about_entity_id = $1 returning id",
                    party_id, sc.call_event_id)
                if closed:
                    await c.execute(
                        "update scheduled_jobs set status = 'cancelled' where status = 'queued'"
                        " and commitment_id = any($1::uuid[])", [r["id"] for r in closed])
                    result["reminders_closed"] = len(closed)
        else:
            await ensure_edge(sc, sc.business_entity_id, "pays", party_id,
                              {"last_for": d["category"], "last_on": occurred.date().isoformat()})
        queue_embed(sc, [party_id])
        result.update(await details_note(sc, party_id))     # an advance may be one of the things still to collect
        if d["direction"] == "in":
            result["share"] = await receipt_for(sc, party_id, d, rows, result.get("still_pending_inr"))
    return result


async def receipt_for(sc: SellerCtx, party_id: Any, d: dict[str, Any], rows: list[tuple[Any, Decimal]],
                      pending: Any) -> dict[str, Any]:
    """What the payer can be sent the moment their money is recorded: every figure from the records."""
    from ..sharing import whatsapp_link
    from .share_tools import business_name, phone_of

    when = datetime.fromisoformat(d["occurred_at"])
    orders = [f"#{x['order_no']}" for x in d["allocations"] if D(x["amount"]) > 0]
    lines = [f"{business_name(sc)} - receipt", f"Received {inr(d['amount'])} from {d['party_name']}"
             + (f" by {d['method'].upper() if d['method'] == 'upi' else d['method']}" if d["method"] else "")
             + f" on {when:%d %b %Y}."]
    if orders:
        lines.append("For order " + ", ".join(orders) + ".")
    if pending is not None:
        lines.append(f"Balance pending: {inr(pending)}." if D(str(pending)) > 0 else "Nothing pending. Thank you!")
    text = "\n".join(lines)
    phone = await phone_of(sc, party_id)
    return {"kind": "receipt", "to": d["party_name"], "phone": phone, "text": text, "link": whatsapp_link(phone, text),
            "amount_inr": d["amount"], "preview": lines[1:]}


@tool(
    "record_money", model=RecordMoneyArgs, kind="write",
    description="""Record money received (in) or paid out (out): a customer's payment, an advance, a
    refund, a purchase, an expense, a salary. A payment from a customer is applied to their oldest
    unpaid order first unless an order number is given. Pending amounts are never stored; they are
    always the order total minus what has been received.""",
)
async def record_money(sc: SellerCtx, a: RecordMoneyArgs) -> dict[str, Any]:
    return await submit(sc, await plan_record_money(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# Stock
# ---------------------------------------------------------------------------


class StockMoveArgs(BaseModel):
    material: str = Field(description="Raw material name or id.")
    qty: float = Field(gt=0)
    unit: str = Field(description="kg, g, litre, ml, pc...")
    direction: Literal["in", "out", "count"] = Field(description=(
        "in = bought or received. out = used, spoiled or given away. count = what is on hand right now, as the "
        "owner counted or said it ('25 kg rice undi'): the difference from the records is worked out."))
    reason: str | None = Field(None, description="purchase, batch, wastage, correction.")
    cost_inr: float | None = Field(None, gt=0, description=(
        "For a purchase: what was paid for this material. It is saved as an expense too, so do not also "
        "call record_money for the same purchase."))
    supplier: str | None = Field(None, description="Who it was bought from.")
    confidence: float = conf()


async def paid_in_this_message(sc: SellerCtx) -> tuple[Decimal, Decimal, Decimal]:
    """Money going out that was already proposed or saved earlier in this same owner message:
    (payments, stock costs counted inside those payments, stock costs that are expenses of their own).
    One bill often arrives as a payment and as its stock lines. The money is counted once."""
    if sc.turn_id is None:
        return Decimal(0), Decimal(0), Decimal(0)
    rows = await sc.conn.fetch(
        "select p.tool_name, p.args, p.validation from proposals p join events e on e.id = p.event_id"
        " where e.parent_event_id = $1 and coalesce(p.outcome, '') <> 'declined'", sc.turn_id)
    paid = covered = own = Decimal(0)
    for r in rows:
        if r["tool_name"] == "record_money" and (r["args"] or {}).get("direction") == "out":
            paid += D((r["args"] or {}).get("amount_inr") or 0)
        elif r["tool_name"] == "record_stock_move":
            plan = (r["validation"] or {}).get("plan") or {}
            if plan.get("paid_elsewhere"):
                covered += D(plan.get("cost") or 0)
            else:
                own += D(plan.get("cost") or 0)
    return paid, covered, own


@planner("record_stock_move", StockMoveArgs)
async def plan_stock_move(sc: SellerCtx, a: StockMoveArgs) -> Plan:
    notes: list[str] = []
    reasons: list[str] = []
    material, assumption = await pick_entity(sc, a.material, kinds=["material"], what="raw material", required=False)
    if assumption:
        reasons.append(assumption.rstrip("."))
    name = material["name"] if material else a.material.strip()
    if material is None:
        notes.append(f"{name} is a new raw material, added now.")
    supplier, supplier_name = None, None
    if a.supplier:
        supplier, assumption = await pick_entity(
            sc, a.supplier, exclude=(*NOT_A_PARTY, "business"), what="supplier", required=False)
        if assumption:
            reasons.append(assumption.rstrip("."))
        supplier_name = supplier["name"] if supplier else a.supplier.strip()
        if supplier is None:
            notes.append(f"{supplier_name} is a new supplier, added now.")
    unit = norm_key(a.unit) or "kg"
    qty = D(a.qty)
    reason = norm_key(a.reason or "") or ("purchase" if a.direction == "in" else "batch")
    on_hand = Decimal(0)
    if material is not None:
        on_hand = await sc.conn.fetchval(
            "select coalesce(sum(case when direction = 'in' then qty else -qty end), 0) from stock_moves"
            " where material_entity_id = $1 and unit = $2", material["id"], unit)
    if a.direction == "out" and material is not None and qty > on_hand:
        reasons.append(f"only {qty_str(on_hand)} {unit} of {name} is in stock")
    from . import time_tools                # imported here: time_tools itself imports this module
    material_id = str(material["id"]) if material else None
    if a.direction == "count":
        # A count sets the level. What is saved is the difference, so the history still adds up.
        summary = f"Stock count: {qty_str(qty)} {unit} {name}"
        if material is not None and on_hand != qty:
            summary += f" (the records said {qty_str(on_hand)} {unit})"
        rework = await time_tools.plan_rework_stock(sc, material_id, name, unit, level=qty)
        return Plan("record_stock_move", "low", summary, {
            "rework": rework,
            "material_id": str(material["id"]) if material else None, "material_name": name,
            "supplier_id": None, "supplier_name": None, "qty": str(abs(qty - on_hand)), "unit": unit,
            "direction": "in" if qty >= on_hand else "out", "reason": "count", "cost": None,
            "paid_elsewhere": False, "nothing_moved": qty == on_hand,
        }, reasons, notes + time_tools.rework_notes(rework))
    paid_elsewhere = False
    if a.direction == "in" and a.cost_inr:
        paid, covered, _ = await paid_in_this_message(sc)
        paid_elsewhere = paid - covered >= money(a.cost_inr)
    if a.direction == "in":
        summary = f"Stock in: {qty_str(qty)} {unit} {name}"
        if supplier_name:
            summary += f" from {supplier_name}"
        if a.cost_inr and paid_elsewhere:
            summary += f", {inr(a.cost_inr)} (inside the payment already noted, not a second expense)"
        elif a.cost_inr:
            summary += f", paid {inr(a.cost_inr)}"
    else:
        summary = f"Stock out: {qty_str(qty)} {unit} {name} ({reason})"
    rework = await time_tools.plan_rework_stock(sc, material_id, name, unit, added=qty if a.direction == "in" else -qty)
    notes += time_tools.rework_notes(rework)
    return Plan("record_stock_move", "money", summary, {
        "rework": rework,
        "material_id": str(material["id"]) if material else None, "material_name": name,
        "supplier_id": str(supplier["id"]) if supplier else None, "supplier_name": supplier_name,
        "qty": str(qty), "unit": unit, "direction": a.direction, "reason": reason,
        "cost": str(money(a.cost_inr)) if a.cost_inr else None, "paid_elsewhere": paid_elsewhere,
    }, reasons, notes)


@applier("record_stock_move")
async def apply_stock_move(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    c = sc.conn
    material_id = d["material_id"] or await create_node(sc, "material", d["material_name"])
    supplier_id = d["supplier_id"]
    if supplier_id is None and d["supplier_name"]:
        supplier_id = await create_node(sc, "person", d["supplier_name"], {"role": "supplier"})
    ledger_id = None
    if d["cost"] and not d.get("paid_elsewhere"):
        ledger_id = await c.fetchval(
            "insert into ledger (seller_id, direction, amount_inr, counterparty_entity_id, category, note,"
            " source_event_id) values ($1, 'out', $2, $3, 'purchase', $4, $5) returning id",
            sc.seller_id, D(d["cost"]), supplier_id, f"{qty_str(d['qty'])} {d['unit']} {d['material_name']}",
            sc.call_event_id)
    if not d.get("nothing_moved"):
        await c.execute(
            "insert into stock_moves (seller_id, material_entity_id, direction, qty, unit, reason, ledger_id,"
            " source_event_id) values ($1, $2, $3, $4, $5, $6, $7, $8)",
            sc.seller_id, material_id, d["direction"], D(d["qty"]), d["unit"], d["reason"], ledger_id, sc.call_event_id)
    touched = [material_id]
    if supplier_id:
        attrs: dict[str, Any] = {"last_on": sc.now.date().isoformat()}
        if d["cost"]:
            attrs["last_price_per_" + d["unit"]] = str(money(D(d["cost"]) / D(d["qty"])))
        await ensure_edge(sc, supplier_id, "supplies", material_id, attrs)
        await link_to_business(sc, supplier_id, "supplier")
        touched.append(supplier_id)
    sc.touch(*touched)
    queue_embed(sc, touched)
    on_hand = await c.fetchval(
        "select coalesce(sum(case when direction = 'in' then qty else -qty end), 0) from stock_moves"
        " where material_entity_id = $1 and unit = $2", material_id, d["unit"])
    out: dict[str, Any] = {"stock": {"material": d["material_name"], "on_hand": f"{qty_str(on_hand)} {d['unit']}"}}
    if d.get("rework"):         # reminders about this running out, moved by the sum they came from
        from .time_tools import apply_rework
        moved = await apply_rework(sc, d["rework"])
        if moved:
            out["moved"] = moved
    # A reminder that only says in words that it rests on this stock cannot be moved in code.
    # The assistant is told, so it works the time out again in the same reply.
    resting = await c.fetch(
        "select id, title, rests_on, coalesce(remind_at, due_at) as at from commitments"
        " where status in ('open', 'snoozed') and rests_on is not null and uses is null"
        " and created_from_event_id is distinct from $1"
        " and coalesce(remind_at, due_at) > now() order by coalesce(remind_at, due_at) limit 20", sc.call_event_id)
    name = fold(d["material_name"])
    recheck = [{"id": sid(r["id"]), "reminder": r["title"], "when": human(r["at"].astimezone(sc.now.tzinfo), sc.now),
                "rests_on": r["rests_on"]} for r in resting if name and name in fold(r["rests_on"])]
    if recheck:
        out["recheck"] = recheck[:3]
    return out


@tool(
    "record_stock_move", model=StockMoveArgs, kind="write",
    description="""Record raw material coming in (bought, received), going out (used in a batch,
    spoiled), or counted (what is on hand now). With cost_inr on a purchase, the expense is saved too,
    and the supplier is linked to the material in the graph. A reminder about this stock running out
    moves by itself: the result lists it under "moved". If the result carries "recheck" instead, a
    reminder rests on this stock in words only: work its time out again.""",
)
async def record_stock_move(sc: SellerCtx, a: StockMoveArgs) -> dict[str, Any]:
    return await submit(sc, await plan_stock_move(sc, a), a.confidence, a)
