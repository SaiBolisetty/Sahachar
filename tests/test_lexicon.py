"""The same thing in another language. `fold` already makes "Sunitha" and "సునీత" one name;
the lexicon makes "nimmakaya", "lemon pickle" and "nimbu ka achar" one product. Tests in this
module share one seller and build on each other, in order."""
from __future__ import annotations

import pytest

from mcp_server import lexicon
from mcp_server.lexicon import GROUPS, expand, same_thing, synonyms, translations
from mcp_server.util import fold
from tests.conftest import Caller, make_seller, purge_seller

# ---------------------------------------------------------------------------
# The lexicon on its own
# ---------------------------------------------------------------------------


def test_groups_cover_the_trade_in_three_languages():
    assert len(GROUPS) >= 80
    folded = [fold(w) for g in GROUPS for w in g]
    assert all(folded), "every word must survive folding"
    assert all(len(g) >= 2 for g in GROUPS)
    assert any(0x0C00 <= ord(ch) <= 0x0C7F for w in GROUPS[0] for ch in w)   # Telugu script
    assert any(0x0900 <= ord(ch) <= 0x097F for w in GROUPS[0] for ch in w)   # Devanagari


def test_synonyms_cross_language_and_script():
    assert {"lemon", "nimbu", "నిమ్మకాయ", "नींबू"} <= synonyms("nimmakaya")      # Telugu, Roman
    assert {"lemon", "nimmakaya", "nimbu"} <= synonyms("నిమ్మకాయ")              # Telugu script
    assert {"lemon", "nimmakaya"} <= synonyms("नींबू")                          # Devanagari
    assert {"nimmakaya", "nimbu", "नींबू"} <= synonyms("Lemon")                 # English, any case
    assert {"biyyam", "rice", "బియ్యం"} <= synonyms("Chawal")
    assert {"chawal", "rice", "चावल"} <= synonyms("బియ్యం")
    assert {"aam", "mango", "आम", "మామిడికాయ"} <= synonyms("mamidikaya")
    assert {"jaggery", "gur", "गुड़", "బెల్లం"} <= synonyms("bellam")
    assert {"salary", "jeetham", "జీతం"} <= synonyms("tankhwah")
    assert {"mango pickle", "aam ka achar", "ఆవకాయ"} <= synonyms("avakaya")
    assert {"nimbu ka achar", "nimmakaya pachadi", "नींबू का अचार"} <= synonyms("Lemon pickle")
    assert {"ginger", "adrak", "अदरक"} <= synonyms("allam")
    assert {"garlic", "vellulli", "लहसुन"} <= synonyms("lahsun")
    assert {"oil", "noone", "tel"} <= synonyms("तेल")
    assert synonyms("lemons") >= {"nimmakaya"} and synonyms("chepalu") >= {"fish", "machli"}   # plurals
    assert synonyms("xyzzy") == set() and synonyms("") == set()


def test_expand_widens_a_list():
    out = expand(["biyyam", "noone", "something else"])
    assert {"biyyam", "rice", "chawal", "noone", "oil", "tel", "something else"} <= out


def test_same_thing_is_meaning_not_a_shared_word():
    assert same_thing("lemon pickle", "Nimmakaya 500g")
    assert same_thing("nimbu ka achar", "Nimmakaya")
    assert same_thing("नींबू का अचार", "Nimmakaya")
    assert same_thing("nimmakaya", "Lemon pickle 250g")
    assert same_thing("avakaya", "Mango pickle 1kg") and same_thing("mango pickle", "Avakaya")
    assert same_thing("mango", "Avakaya") and same_thing("achar", "Avakaya")
    assert same_thing("noone", "Oil") and same_thing("mamidikaya", "Raw mango")
    # Sharing the word "pickle" is not being the same pickle.
    assert not same_thing("lemon pickle", "Mango pickle 500g")
    assert not same_thing("lemon pickle", "Avakaya")
    # Adding a thing the lexicon knows no compound for is a different thing.
    assert not same_thing("lemon rice", "Nimmakaya")
    assert not same_thing("nimmakaya special", "Lemon pickle 500g")
    assert not same_thing("biryani", "Nimmakaya") and not same_thing("Sunitha", "Lemon pickle")


def test_translations_name_the_whole_product_only():
    other = translations("Nimmakaya pickle 500g")
    assert "lemon pickle" in other and "nimbu ka achar" in other
    assert "nimmakaya pickle" not in other                       # already in the name
    assert {"lemon", "nimbu", "नींबू"} <= set(translations("Nimmakaya 500g"))
    assert {"rice", "chawal"} <= set(translations("Biyyam 25kg"))
    assert "aam" not in translations("Mamidikaya")              # two letters after folding: too noisy
    assert translations("Pachadi") == []                        # pickle or chutney: not for us to say
    assert translations("Kodi biryani") == []                   # two things: no word names the whole
    assert translations("Sunitha") == []


# ---------------------------------------------------------------------------
# Through the tools
# ---------------------------------------------------------------------------


async def total_for(call: Caller, item: str, qty: int = 1):
    res = await call("compute", kind="order_total", lines=[{"item": item, "qty": qty}])
    return res


@pytest.mark.asyncio(loop_scope="session")
async def test_nimmakaya_is_found_as_lemon_pickle(call):
    added = await call("set_item", name="Nimmakaya 500g", price_inr=300)
    assert added["status"] == "done" and added["created"] is True, added
    assert {"lemon", "nimbu"} <= set(added["product"]["also_called"])
    assert len(added["product"]["also_called"]) <= 6

    order = await call("record_order", customer="Radha", lines=[{"item": "lemon pickle", "qty": 1}])
    assert order["status"] == "done", order
    assert order["order"]["total_inr"] == 300
    for said in ("nimbu ka achar", "नींबू का अचार", "nimmakaya pachadi", "నిమ్మకాయ", "lime pickle 500g"):
        priced = await total_for(call, said)
        assert priced.get("total_inr") == 300, (said, priced)
        assert priced["lines"][0]["product"] == "Nimmakaya 500g"
    # The other-language aliases also let the owner's own words light the product up.
    begin = await call("turn_begin", text="Radha ki oka lemon pickle pampali")
    assert "Nimmakaya 500g" in {m["name"] for m in begin["mentions"]}


@pytest.mark.asyncio(loop_scope="session")
async def test_sizes_stay_apart_across_languages(call):
    small = await call("set_item", name="Nimmakaya 250g", price_inr=160)
    assert small["status"] == "done" and small["created"] is True, small
    assert (await total_for(call, "lemon pickle 250g"))["total_inr"] == 160
    assert (await total_for(call, "nimbu achar 500g"))["total_inr"] == 300
    unsized = await total_for(call, "lemon pickle")
    assert unsized["status"] == "ambiguous"
    assert {c["name"] for c in unsized["candidates"]} == {"Nimmakaya 500g", "Nimmakaya 250g"}
    assert (await total_for(call, "lemon pickle 1kg"))["status"] == "not_found"


@pytest.mark.asyncio(loop_scope="session")
async def test_an_exact_product_is_never_shadowed_by_a_synonym(call, app, seller):
    assert (await call("set_item", name="Avakaya", price_inr=400, unit="kg"))["created"] is True
    big = await call("set_item", name="Mango pickle 1kg", price_inr=420)
    if big["status"] == "needs_confirmation":       # "close to Avakaya" is a fair question; the owner says yes
        assert "Avakaya" in " ".join(big["why"])
        big = await call("confirm", proposal_id=big["proposal_id"], answer="yes")
    assert big["status"] == "done" and big["created"] is True, big
    async with app.db.seller_tx(seller) as conn:
        aliases = await conn.fetchval("select aliases from entities where name = 'Mango pickle 1kg'")
    assert fold("avakaya") not in {fold(a) for a in aliases}  # another product's name is never borrowed

    exact = await call("record_order", customer="Lakshmi", lines=[{"item": "avakaya", "qty": 1}])
    assert exact["status"] == "done" and exact["order"]["total_inr"] == 400, exact
    assert (await total_for(call, "Mango pickle 1kg"))["total_inr"] == 420
    # A word that fits both is not decided by the lexicon: the owner is asked.
    both = await total_for(call, "mamidikaya")
    assert both["status"] == "ambiguous"
    assert {c["name"] for c in both["candidates"]} == {"Avakaya", "Mango pickle 1kg"}


@pytest.mark.asyncio(loop_scope="session")
async def test_things_the_lexicon_does_not_know_are_still_refused(call):
    for said in ("biryani", "lemon rice", "chicken curry"):
        res = await call("record_order", customer="Radha", lines=[{"item": said, "qty": 1}])
        assert res["status"] == "not_found", (said, res)
        assert "Nimmakaya 500g" in res["problems"][0]            # the catalogue is offered instead


@pytest.mark.asyncio(loop_scope="session")
async def test_raw_materials_too(call):
    bought = await call("record_stock_move", material="Biyyam", qty=25, unit="kg", direction="in")
    assert bought["status"] == "done" and bought["stock"]["on_hand"] == "25 kg", bought
    used = await call("record_stock_move", material="rice", qty=5, unit="kg", direction="out")
    assert used["status"] == "done", used
    assert used["stock"] == {"material": "Biyyam", "on_hand": "20 kg"}


@pytest.mark.asyncio(loop_scope="session")
async def test_a_person_is_not_a_thing(call):
    assert (await call("remember_entity", kind="customer", name="Sona"))["status"] == "done"
    # "gold" and "sona" are one word in the lexicon, but a person is never found through it.
    res = await call("record_money", direction="in", amount_inr=100, counterparty="gold", confidence=0.95)
    assert res["status"] == "needs_confirmation", res
    assert "gold is not someone I know yet" in " ".join(res["why"])
    graph = await call("inspect_graph")
    sona = next(n for n in graph["nodes"] if n["name"] == "Sona")
    assert sona["kind"] == "person" and sona["aliases"] == []


@pytest.mark.asyncio(loop_scope="session")
async def test_the_reverse_lemon_pickle_is_found_as_nimmakaya(app, brain):
    other = await make_seller(brain, name="Lakshmi", business="Lakshmi Pickles")
    try:
        theirs = Caller(brain, other)
        added = await theirs("set_item", name="Lemon pickle", price_inr=200)
        assert added["status"] == "done" and added["created"] is True, added
        assert "nimbu ka achar" in added["product"]["also_called"]
        for said in ("nimmakaya", "నిమ్మకాయ", "nimbu", "nimmakaya pachadi", "नींबू का अचार"):
            priced = await theirs("compute", kind="order_total", lines=[{"item": said, "qty": 2}])
            assert priced.get("total_inr") == 400, (said, priced)
            assert priced["lines"][0]["product"] == "Lemon pickle"
        assert (await theirs("compute", kind="order_total", lines=[{"item": "avakaya", "qty": 1}]))["status"] == "not_found"
    finally:
        await purge_seller(app, other)


def test_lookups_are_a_dictionary_not_a_scan():
    assert isinstance(lexicon._INDEX, dict) and len(lexicon._INDEX) > len(GROUPS)
    assert lexicon._INDEX[fold("nimmakaya")] == lexicon._INDEX[fold("నిమ్మకాయ")]
