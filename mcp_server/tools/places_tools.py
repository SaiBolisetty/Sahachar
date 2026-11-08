"""What is around the business: one tool that asks Google Maps.

"Naaku daggarlo competitors unnara?", "ikkada wholesale market ekkada?", "courier office
daggarlo unda?" are questions about the street outside, which neither the owner's records nor
the model's memory can answer. `find_nearby` asks the Places API for what the owner is looking
for around where the business is, works out how far each place is, and hands the channel what
it needs to show them as cards.

What goes to Google is a kind of place and an area. Code refuses a search that names one of
the owner's people or carries a phone number. The key travels in a header, never in an address.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, time as dtime
from typing import Any
from urllib.parse import quote_plus

import httpx
from pydantic import BaseModel, Field

from ..memory import add_usage
from ..registry import SellerCtx, ToolProblem, tool
from ..util import fold
from .knowledge_tools import keep_private

logger = logging.getLogger("brain")

SEARCH = "https://places.googleapis.com/v1/places:searchText"
# What is asked for decides what Google charges: these fields are its "Enterprise" text search.
FIELDS = ",".join("places." + name for name in (
    "displayName", "primaryTypeDisplayName", "shortFormattedAddress", "formattedAddress", "location",
    "rating", "userRatingCount", "currentOpeningHours.openNow", "businessStatus", "googleMapsUri"))
WHERE = "places.location,places.formattedAddress"
# Facts about the business that say where it is, most exact first.
LOCATION_KEYS = ("address", "location", "area", "locality", "landmark", "street", "city", "town", "village", "pincode",
                 "pin_code")
OFF = "Answer from what you know instead, and say you could not check the map."
TRANSPORT: Any = None       # tests put a stand-in for Google here


class NearbyArgs(BaseModel):
    what: str = Field(min_length=2, max_length=80, description=(
        "What to look for, in plain English, the way it is typed into a map: 'PG hostels', 'pickle shops', "
        "'wholesale vegetable market', 'courier office'. For competitors, the owner's own kind of business."))
    near: str | None = Field(None, max_length=120, description=(
        "An area or city, only when the owner named one other than their own. Leave empty for around the business."))
    within_km: float = Field(3, gt=0, le=50, description="How far to look. 3 unless the owner said otherwise.")


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line distance between two (latitude, longitude) points."""
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


async def ask_google(sc: SellerCtx, body: dict[str, Any], fields: str) -> list[dict[str, Any]]:
    key = sc.app.settings.google_maps_api_key
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0), transport=TRANSPORT) as http:
            response = await http.post(SEARCH, json=body, headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": fields})
    except httpx.HTTPError as e:
        logger.warning("map lookup failed (%s)", type(e).__name__)
        raise ToolProblem("invalid", "The map lookup did not work just now. " + OFF) from e
    if response.status_code != 200:
        logger.warning("map lookup refused: %s %s", response.status_code, response.text[:200].replace(key, "[key]"))
        raise ToolProblem("invalid", "The map lookup did not work just now. " + OFF)
    return response.json().get("places") or []


async def where_is_the_business(sc: SellerCtx) -> str | None:
    """The business's own location as the owner gave it, from the facts saved about the business."""
    rows = await sc.conn.fetch(
        "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null"
        " and predicate = any($2::text[])", sc.business_entity_id, list(LOCATION_KEYS))
    said = {r["predicate"]: str(r["object_value"]).strip() for r in rows if str(r["object_value"] or "").strip()}
    parts: list[str] = []
    for key in LOCATION_KEYS:
        if key in said and fold(said[key]) not in fold(" ".join(parts)):
            parts.append(said[key])
    return ", ".join(parts)[:160] or None


async def locate(sc: SellerCtx, text: str, own: bool) -> tuple[tuple[float, float], str, int]:
    """(latitude, longitude), how Google names the spot, and how many calls it took. The business's
    own spot is looked up once and kept, until the owner gives a different address."""
    kept = (sc.seller.get("settings") or {}).get("geo") or {}
    if own and kept.get("text") == fold(text):
        return (kept["lat"], kept["lng"]), kept["label"], 0
    found = await ask_google(sc, {"textQuery": text, "regionCode": "IN", "languageCode": "en", "maxResultCount": 1}, WHERE)
    spot = (found[0].get("location") or {}) if found else {}
    if "latitude" not in spot:
        raise ToolProblem("invalid", f"Google Maps could not find '{text}'. Ask the owner for the area and the city, "
                          "or a well-known landmark nearby.")
    point, label = (spot["latitude"], spot["longitude"]), found[0].get("formattedAddress") or text
    if own:
        await sc.conn.execute(
            "update sellers set settings = settings || jsonb_build_object('geo', $2::jsonb) where id = $1",
            sc.seller_id, {"text": fold(text), "lat": point[0], "lng": point[1], "label": label})
    return point, label, 1


@tool(
    "find_nearby", model=NearbyArgs, kind="read",
    description="""Find places around the business on Google Maps: others in the same trade, suppliers,
    wholesale markets, courier or repair shops, banks. Use it when the owner asks what is nearby or who
    their competitors are, and on your own when it plainly helps what they are doing: they need a
    supplier, or ask how to get more customers and have never looked at who else is around. Say the
    nearest few with distance and rating. The owner sees them as cards with a map link, so paste no links.""",
)
async def find_nearby(sc: SellerCtx, a: NearbyArgs) -> dict[str, Any]:
    s = sc.app.settings
    if not s.maps_ready:
        raise ToolProblem("invalid", "The map lookup is switched off here. " + OFF)
    what, near = " ".join(a.what.split()), " ".join((a.near or "").split()) or None
    # The kind of place must not name one of the owner's people. An area is left alone: half the
    # localities in India share a name with somebody ("Lakshmi Nagar"). Phone numbers go in neither.
    await keep_private(sc, what, "a map lookup")
    if near and sum(ch.isdigit() for ch in near) >= 10:
        raise ToolProblem("invalid", "Leave phone numbers out of a map lookup. Give an area or a city.")
    midnight = datetime.combine(sc.now.date(), dtime.min, tzinfo=sc.now.tzinfo)
    used = await sc.conn.fetchval(
        "select count(*) from events where kind = 'tool_result' and payload->>'tool' = 'find_nearby'"
        " and payload->>'status' = 'ok' and occurred_at >= $1", midnight)
    if used >= s.nearby_daily_limit:
        raise ToolProblem("invalid", "Today's map lookups are used up. " + OFF)

    home = await where_is_the_business(sc)
    # The model sometimes passes the business's own address as `near`. That is still home, so the
    # spot kept from last time is used instead of asking Google for it again.
    if near and home and fold(near) == fold(home):
        near = None
    origin = near or home
    if not origin:
        raise ToolProblem("invalid", "I do not know where the business is. Ask the owner the area and the city, save it "
                          "with remember_fact (subject business, predicate address), then call this again.")
    centre, label, calls = await locate(sc, origin, own=near is None)
    found = await ask_google(sc, {
        "textQuery": what, "regionCode": "IN", "languageCode": "en", "maxResultCount": 15,
        "locationBias": {"circle": {"center": {"latitude": centre[0], "longitude": centre[1]},
                                    "radius": min(a.within_km * 1000, 50_000.0)}}}, FIELDS)
    calls += 1

    mine = fold(sc.seller.get("business_name") or "")
    places: list[dict[str, Any]] = []
    for p in found:
        spot = p.get("location") or {}
        name = ((p.get("displayName") or {}).get("text") or "").strip()
        if not name or "latitude" not in spot or p.get("businessStatus") == "CLOSED_PERMANENTLY":
            continue
        km = distance_km(centre, (spot["latitude"], spot["longitude"]))
        if km > a.within_km * 1.5:                  # the circle is a preference to Google, not a fence
            continue
        if near is None and mine and km < 0.2 and (fold(name) == mine or mine in fold(name)):
            continue                                # the owner's own listing is not a competitor
        places.append({
            "name": name, "kind": (p.get("primaryTypeDisplayName") or {}).get("text"), "km": round(km, 1),
            "rating": p.get("rating"), "ratings": p.get("userRatingCount"),
            "open_now": (p.get("currentOpeningHours") or {}).get("openNow"),
            "address": p.get("shortFormattedAddress") or p.get("formattedAddress"), "url": p.get("googleMapsUri")})
    places.sort(key=lambda p: p["km"])
    places = places[:8]

    cost = calls * s.price_places_usd_per_1k / 1000 * s.usd_inr
    await add_usage(sc.conn, sc.seller_id, budget_inr=s.budget_inr, cost_inr=cost)
    shown = f"within {a.within_km:g} km of {label}"
    return {
        "status": "ok", "what": what, "near": label, "count": len(places),
        # For the model: enough to talk about them. Addresses and links are for the screen.
        "places": [{k: p[k] for k in ("name", "kind", "km", "rating", "ratings", "open_now") if p[k] is not None}
                   for p in places],
        "says": f"Found {len(places)} on Google Maps {shown}." if places else f"Google Maps shows none {shown}.",
        "note": "These are Google Maps listings, not the owner's records. Say so, and that ratings are Google's.",
        "_display": {"what": what, "near": label, "places": places, "cost_inr": round(cost, 3),
                     "more": "https://www.google.com/maps/search/?api=1&query=" + quote_plus(f"{what} near {label}")},
    }
