"""What is around the business, from Google Maps: a stand-in answers for Google, so nothing here
calls the real service. It checks what is sent, what comes back for the model and for the screen,
the privacy line, the daily limit and the cost."""
from __future__ import annotations

import dataclasses
import json

import httpx
import pytest

from channels.agent import Agent
from mcp_server.tools import places_tools
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
KEY = "AIza-test-key-not-real"
AMEERPET = (17.4375, 78.4483)
KUKATPALLY = (17.4849, 78.4138)


def around(km: float) -> dict:
    return {"latitude": AMEERPET[0] + km * 0.009, "longitude": AMEERPET[1]}


def listing(name, km, kind="Hostel", rating=None, ratings=None, open_now=None, status="OPERATIONAL") -> dict:
    out = {"displayName": {"text": name}, "primaryTypeDisplayName": {"text": kind}, "location": around(km),
           "shortFormattedAddress": f"{name} Road, Ameerpet", "businessStatus": status,
           "googleMapsUri": f"https://maps.google.com/?cid={abs(hash(name)) % 10**9}"}
    if rating is not None:
        out["rating"], out["userRatingCount"] = rating, ratings
    if open_now is not None:
        out["currentOpeningHours"] = {"openNow": open_now}
    return out


class Google:
    """Stands in for the Places API and remembers every request."""

    def __init__(self) -> None:
        self.asked: list[tuple[dict, str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.asked.append((body, request.headers.get("x-goog-fieldmask", ""), str(request.url)))
        assert request.headers["x-goog-api-key"] == KEY and KEY not in str(request.url)
        if request.headers["x-goog-fieldmask"] == places_tools.WHERE:          # where is this place?
            text = body["textQuery"].lower()
            if "nowhere" in text:
                return httpx.Response(200, json={"places": []})
            spot = KUKATPALLY if "kukatpally" in text else AMEERPET
            return httpx.Response(200, json={"places": [{"location": {"latitude": spot[0], "longitude": spot[1]},
                                                         "formattedAddress": f"{body['textQuery']}, Hyderabad, Telangana, India"}]})
        assert body["locationBias"]["circle"]["radius"] == 3000.0
        return httpx.Response(200, json={"places": [
            listing("Far Away PG", 6.0, rating=4.5, ratings=300),                       # outside the circle
            listing("Comfort Stay PG", 2.4),
            listing("Sai Pickles", 0.05, kind="Pickle shop"),                             # the owner's own listing
            listing("Old Hostel", 0.5, status="CLOSED_PERMANENTLY"),
            listing("Green Nest PG", 1.1, rating=3.9, ratings=41, open_now=False),
            listing("Sri Sai Ladies Hostel", 0.3, rating=4.2, ratings=120, open_now=True),
        ]})


@pytest.fixture
def google(app, monkeypatch):
    stand_in = Google()
    monkeypatch.setattr(places_tools, "TRANSPORT", httpx.MockTransport(stand_in))
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, google_maps_api_key=KEY, nearby_daily_limit=10))
    return stand_in


async def meter(app, seller) -> float:
    async with app.db.admin_tx() as conn:
        return float(await conn.fetchval("select coalesce(sum(cost_inr), 0) from usage_monthly where seller_id = $1", seller))


async def test_switched_off_without_a_key_and_hidden_from_the_model(app, brain, call, monkeypatch):
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, google_maps_api_key=None))
    gone = await call("find_nearby", what="PG hostels")
    assert gone["status"] == "invalid" and "switched off" in gone["problems"][0]
    declared = await Agent(app.settings, brain, FakeGenai([])).declarations()
    assert "find_nearby" not in [d.name for d in declared.function_declarations]
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, google_maps_api_key=KEY))
    declared = await Agent(app.settings, brain, FakeGenai([])).declarations()
    assert "find_nearby" in [d.name for d in declared.function_declarations]


async def test_it_asks_where_the_business_is_before_looking(call, google):
    lost = await call("find_nearby", what="PG hostels")
    assert lost["status"] == "invalid" and "where the business is" in lost["problems"][0]
    assert google.asked == []                                                     # nothing sent to Google


async def test_nearby_places_come_back_nearest_first_without_the_owners_own(app, call, google):
    await call("remember_fact", subject="business", predicate="address", value="Ameerpet, Hyderabad", confidence=1.0)
    before = await meter(app, call.seller_id)
    found = await call("find_nearby", what="PG hostels")
    assert found["status"] == "ok", found
    assert [p["name"] for p in found["places"]] == ["Sri Sai Ladies Hostel", "Green Nest PG", "Comfort Stay PG"]
    assert found["places"][0] == {"name": "Sri Sai Ladies Hostel", "kind": "Hostel", "km": 0.3, "rating": 4.2,
                                  "ratings": 120, "open_now": True}
    assert "url" not in found["places"][0] and "address" not in found["places"][0]      # links are for the screen
    assert found["near"] == "Ameerpet, Hyderabad, Hyderabad, Telangana, India" and found["count"] == 3
    assert found["says"].startswith("Found 3 on Google Maps within 3 km") and "not the owner's records" in found["note"]
    shown = found["_display"]
    assert shown["places"][0]["url"].startswith("https://maps.google.com/") and shown["places"][0]["address"]
    assert shown["more"] == "https://www.google.com/maps/search/?api=1&query=PG+hostels+near+Ameerpet%2C+Hyderabad%2C+Hyderabad%2C+Telangana%2C+India"
    # two calls the first time: where the business is, then what is around it
    assert [mask for _, mask, _ in google.asked] == [places_tools.WHERE, places_tools.FIELDS]
    assert google.asked[0][0]["textQuery"] == "Ameerpet, Hyderabad" and google.asked[1][0]["textQuery"] == "PG hostels"
    assert (await meter(app, call.seller_id)) - before == pytest.approx(2 * 10.5 / 1000 * app.settings.usd_inr, abs=0.001)

    again = await call("find_nearby", what="pickle shops")
    assert again["status"] == "ok" and len(google.asked) == 3                        # the business's spot is kept
    assert google.asked[2][0]["textQuery"] == "pickle shops"
    # The model naming the business's own address as `near` is still home: no second lookup of the spot.
    home = await call("find_nearby", what="courier office", near="ameerpet hyderabad")
    assert home["status"] == "ok" and len(google.asked) == 4 and google.asked[3][1] == places_tools.FIELDS
    assert home["near"] == "Ameerpet, Hyderabad, Hyderabad, Telangana, India"


async def test_somewhere_else_is_looked_up_each_time(call, google):
    found = await call("find_nearby", what="wholesale vegetable market", near="Kukatpally", within_km=3)
    assert found["status"] == "ok" and found["near"].startswith("Kukatpally")
    assert [mask for _, mask, _ in google.asked] == [places_tools.WHERE, places_tools.FIELDS]
    assert google.asked[1][0]["locationBias"]["circle"]["center"]["latitude"] == KUKATPALLY[0]
    lost = await call("find_nearby", what="courier office", near="Nowhere Nagar")
    assert lost["status"] == "invalid" and "could not find 'Nowhere Nagar'" in lost["problems"][0]


async def test_the_owners_people_and_phone_numbers_stay_out(call, google):
    await call("remember_entity", kind="customer", name="Lakshmi Devi", confidence=1.0)
    refused = await call("find_nearby", what="Lakshmi Devi shop")
    assert refused["status"] == "invalid" and "Leave Lakshmi Devi out" in refused["problems"][0]
    assert (await call("find_nearby", what="PG hostels", near="Lakshmi Nagar"))["status"] == "ok"   # an area is fine
    phone = await call("find_nearby", what="PG hostels", near="call 98765 43210")
    assert phone["status"] == "invalid" and "phone" in phone["problems"][0]
    assert all(mask != places_tools.FIELDS or "Lakshmi Devi" not in body["textQuery"] for body, mask, _ in google.asked)


async def test_a_daily_limit_and_a_bad_day_at_google(app, call, google, monkeypatch):
    async with app.db.seller_tx(call.seller_id) as conn:          # earlier tests already looked today
        used = await conn.fetchval("select count(*) from events where kind = 'tool_result'"
                                   " and payload->>'tool' = 'find_nearby' and payload->>'status' = 'ok'")
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, nearby_daily_limit=used + 1))
    assert (await call("find_nearby", what="PG hostels"))["status"] == "ok"
    over = await call("find_nearby", what="PG hostels")
    assert over["status"] == "invalid" and "used up" in over["problems"][0]
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, nearby_daily_limit=10))
    monkeypatch.setattr(places_tools, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(403, json={"error": "denied"})))
    down = await call("find_nearby", what="PG hostels", near="Kukatpally")
    assert down["status"] == "invalid" and "did not work just now" in down["problems"][0]


async def test_the_assistant_shows_them_as_cards(app, brain, seller, google):
    script = [use("find_nearby", what="PG hostels"),
              say("Mee daggarlo moodu hostels unnayi: Sri Sai Ladies Hostel 300 m lo (4.2 rating), Green Nest PG, Comfort Stay PG.\n")]
    agent = Agent(dataclasses.replace(app.settings, memory_pass=False), brain, FakeGenai(script))
    result = await agent.run_turn(seller, "naaku daggarlo competitors unnara?", channel="test")
    assert [s["tool"] for s in result["steps"]] == ["find_nearby"] and result["steps"][0]["status"] == "ok"
    cards = result["places"]
    assert cards["what"] == "PG hostels" and [p["name"] for p in cards["places"]][:2] == ["Sri Sai Ladies Hostel", "Green Nest PG"]
    assert cards["places"][0]["url"] and cards["more"].startswith("https://www.google.com/maps/search/")
    assert "_display" not in result["steps"][0]["result"]                           # the model's view has no links
    assert result["usage"]["cost_inr"] >= cards["cost_inr"] > 0                       # the map calls are in the turn's cost
    assert "Sri Sai Ladies Hostel" in result["reply"] and not result["guard"]
