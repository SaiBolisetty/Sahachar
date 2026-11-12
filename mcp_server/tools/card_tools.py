"""Today's menu card: one picture for the colony's WhatsApp group, the way home sellers already sell.

Made from the records, never typed: what can be ordered today with its price, what is nearly gone,
what needs notice, the shop's own rules, and the link (and a code to scan) to the shop page. In the
owner's language. The picture is kept for a week, like an export.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..cardimage import NoFont, menu_card as draw_card
from ..page_words import MONTHS, WEEKDAYS, day_text
from ..registry import SellerCtx, ToolProblem, tool
from ..sharing import whatsapp_link
from ..util import inr, qty_str
from .customer_tools import shop_profile
from .export_tools import keep_file
from .files_tools import file_path
from .page_tools import availability
from .share_tools import business_name

CARD = {
    "en": {"title": "Today's menu", "order": "Order now", "until": "Same-day orders until {t}", "closed": "Closed on {d}",
           "left": "{q} left today", "notice": "order {n} day ahead", "caption": "{shop}: today's menu. Order here: {link}",
           "scan": "Scan the code or tap the link"},
    "te": {"title": "ఈ రోజు ఉన్నవి", "order": "ఆర్డర్ చేయండి", "until": "{t} లోపు ఆర్డర్లు ఈ రోజే", "closed": "{d} సెలవు",
           "left": "ఈ రోజు {q} మిగిలింది", "notice": "{n} రోజు ముందు చెప్పాలి",
           "caption": "{shop}: ఈ రోజు ఉన్నవి. ఇక్కడ ఆర్డర్ చేయండి: {link}",
           "scan": "కోడ్ స్కాన్ చేయండి లేదా లింక్ నొక్కండి"},
    "hi": {"title": "आज क्या है", "order": "ऑर्डर करें", "until": "{t} तक के ऑर्डर उसी दिन", "closed": "{d} बंद",
           "left": "आज {q} बचा है", "notice": "{n} दिन पहले बताएँ", "caption": "{shop}: आज क्या है। यहाँ ऑर्डर करें: {link}",
           "scan": "कोड स्कैन करें या लिंक दबाएँ"},
}


async def _live_price_list(sc: SellerCtx) -> tuple[str, str]:
    """The shop page the card points to: the price list already shared, or a new one."""
    from .view_tools import ShareListArgs, share_list, view_path
    row = await sc.conn.fetchrow(
        "select id, extract(epoch from expires_at - now()) as left_s from shared_views where kind = 'price_list'"
        " and revoked_at is null and expires_at > now() + interval '1 day'"
        " and coalesce((spec->>'accept_orders')::boolean, true) order by created_at desc limit 1")
    if row is None:
        made = await share_list(sc, ShareListArgs(kind="price_list", confidence=1.0))
        if made.get("status") not in ("ok", "done") or not made.get("share"):
            raise ToolProblem("invalid", "The price list could not be shared, so the card would have no link.")
        page = made["share"]["page"]
    else:
        page = view_path(sc, row["id"], float(row["left_s"]))
    return page, (sc.app.settings.public_url or "") + page


class MenuCardArgs(BaseModel):
    note: str | None = Field(None, max_length=80, description="A line of the owner's own to put on the card, if they gave one.")


@tool("menu_card", model=MenuCardArgs, kind="read",
      description="""Today's menu card: a picture for the owner's WhatsApp groups and status, made from the price list,
      what is available today, the shop's rules and a link to order. Use it when the owner asks for today's menu,
      a card or a post for the group. The figures come from the records.""")
async def menu_card(sc: SellerCtx, a: MenuCardArgs) -> dict[str, Any]:
    lang = (sc.seller.get("primary_language") or "en")[:2]
    words = CARD.get(lang, CARD["en"])
    shop = await shop_profile(sc)
    avail = await availability(sc)
    rows = await sc.conn.fetch(
        "select i.entity_id, i.name, i.unit, app.price_at(i.id) as price from items i join entities e on e.id = i.entity_id"
        " where i.active and e.status = 'active' and app.price_at(i.id) is not null order by i.name")
    sold_out = set(avail.get("sold_out") or [])
    limits = avail.get("items") or {}
    items = []
    for r in rows:
        key = str(r["entity_id"])
        lim = limits.get(key) or {}
        if key in sold_out or (lim.get("full_today") and not lim.get("lead_days")):
            continue                                         # the card shows what can be had (with notice, if it needs it)
        note = None
        if lim.get("lead_days"):
            note = words["notice"].format(n=lim["lead_days"])
        elif lim and float(lim.get("ordered_today") or 0) > 0 and lim.get("left_today") is not None:
            note = words["left"].format(q=f"{qty_str(lim['left_today'])} {lim['unit']}")
        items.append({"name": r["name"], "price": f"{inr(r['price'])} / {r['unit']}", "note": note})
    if not items:
        raise ToolProblem("invalid", "Nothing can be ordered today: every product is sold out or full. No card to make.")

    page, url = await _live_price_list(sc)
    rules = avail.get("rules") or {}
    said = [words["until"].format(t=rules["cutoff"])] if rules.get("cutoff") else []
    closed = rules.get("closed_weekdays") or []
    if closed:
        names = {e: i for i, e in enumerate(WEEKDAYS["en"])}
        said.append(words["closed"].format(d=", ".join(WEEKDAYS[lang][names[c]] if c in names else c for c in closed)))
    if shop.get("delivery"):
        said.append(shop["delivery"])
    if a.note:
        said.insert(0, a.note)
    sub = " · ".join(x for x in (shop.get("address"), f"FSSAI {shop['fssai']}" if shop.get("fssai") else None) if x)
    try:
        png = draw_card({"shop": business_name(sc), "sub": sub, "day": day_text(sc.now.date(), lang), "title": words["title"],
                         "items": items[:10], "footer_title": words["order"], "footer_rules": " · ".join(said),
                         # A signed link is too long to read off a picture: the code carries it, the message has it.
                         "link": url.replace("https://", "").replace("http://", "") if len(url) < 40 else words["scan"],
                         "qr": url})
    except NoFont as e:
        raise ToolProblem("error", str(e)) from e
    day = sc.now.date()
    name = f"menu-{day:%Y-%m-%d}.png"
    file_id = await keep_file(sc, name, "image/png", png)
    caption = words["caption"].format(shop=business_name(sc), link=url)
    share = {"kind": "image", "title": words["title"], "image": file_path(sc, file_id), "name": name, "page": page,
             "url": url, "text": caption, "link": whatsapp_link(None, caption), "count": len(items)}
    more = f" ({len(items) - 10} more are on the page)" if len(items) > 10 else ""
    return {"status": "ok", "share": share,
            "says": f"Today's menu card is ready with {min(len(items), 10)} products{more}, and the link to order."}
