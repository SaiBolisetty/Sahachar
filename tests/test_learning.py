"""Learning from use: a confirmed spelling becomes an alias and a vocabulary entry; a name said one
letter off still points at the person; the owner's earlier phrasings come back as examples; and a
kinship word is never kept as a name."""
from __future__ import annotations

import pytest

from mcp_server.learning import edit_distance, is_kin_word, near_names, owner_examples, remember_heard
from mcp_server.memory import build_context, find_mentions
from mcp_server.registry import SellerCtx, load_seller
from mcp_server.util import fold
from mcp_server.tools.ops_tools import TurnBeginArgs, turn_begin  # noqa: F401  (registers the tool)

pytestmark = pytest.mark.asyncio(loop_scope="session")


def test_kin_words_and_distances():
    assert is_kin_word("amma") and is_kin_word("Amma garu") and is_kin_word("bhaiya ji") and is_kin_word("Mummy")
    assert not is_kin_word("Sunitha") and not is_kin_word("Anna Reddy") and not is_kin_word("")
    assert edit_distance("sunita", "sunitra") == 1 and edit_distance("sunita", "sunita") == 0
    assert edit_distance("sunita", "ramesh") > 1 and edit_distance("ab", "abcd") > 1


async def ctx(app, seller_id):
    """A seller context on an admin connection, the way tools get one, for calling helpers directly."""
    return app, seller_id


async def with_ctx(app, seller_id, fn, turn_id=None):
    from datetime import datetime
    from uuid import UUID
    from zoneinfo import ZoneInfo
    async with app.db.seller_tx(seller_id) as conn:
        seller = await load_seller(conn, seller_id)
        sc = SellerCtx(app=app, conn=conn, identity=None, seller=seller,
                       now=datetime.now(ZoneInfo(seller["timezone"] or "Asia/Kolkata")),
                       turn_id=UUID(str(turn_id)) if turn_id else None, channel="test", thread_key="test")
        return await fn(sc)


async def test_a_corrected_spelling_is_learned_and_then_matches(app, call):
    await call("remember_entity", kind="customer", name="Sunitha", phone="98123 00001", confidence=1.0)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("record_order", customer="Sunitha", lines=[{"item": "Avakaya", "qty": 1}], confidence=1.0)

    # "Soneeta" is nobody yet, so the payment is held; the owner's edit says who was meant
    held = await call("record_money", direction="in", amount_inr=200, counterparty="Soneeta", confidence=0.9)
    assert held["status"] == "needs_confirmation"
    turn = (await call("turn_begin", text="avunu, Sunitha"))["turn_id"]
    done = await call("confirm", proposal_id=held["proposal_id"], answer="edit", edits={"counterparty": "Sunitha"}, _turn=turn)
    assert done["status"] == "done" and done.get("learned") == ["Soneeta"]

    async with app.db.seller_tx(call.seller_id) as conn:
        aliases = await conn.fetchval("select aliases from entities where name = 'Sunitha'")
        word = await conn.fetchrow("select phrase, confirmed, hit_count, target_value from vocabulary where phrase = 'Soneeta'")
    assert "Soneeta" in aliases and word["confirmed"] and word["hit_count"] == 1 and word["target_value"]["meaning"] == "Sunitha"

    # from now on the spelling is simply known: a mention finds her, and a payment needs no question about who
    mentions = await with_ctx(app, call.seller_id, lambda sc: find_mentions(sc, "Soneeta inko 100 ichindi"))
    assert [m["name"] for m in mentions][:1] == ["Sunitha"] and "heard" not in mentions[0]
    paid = await call("record_money", direction="in", amount_inr=100, counterparty="Soneeta", confidence=0.9)
    assert paid["status"] == "done" and paid["recorded"]["with"] == "Sunitha"


async def test_a_name_said_one_letter_off_is_pointed_out_not_invented(app, call):
    near = await with_ctx(app, call.seller_id, lambda sc: near_names(sc, "Sunitra ki 300 ivvali"))
    assert near and near[0]["name"] == "Sunitha" and near[0]["heard"] == "sunitra"
    mentions = await with_ctx(app, call.seller_id, lambda sc: find_mentions(sc, "Sunitra ki 300 ivvali"))
    assert any(m["name"] == "Sunitha" and m.get("heard") == "sunitra" for m in mentions)
    context = await with_ctx(app, call.seller_id, lambda sc: build_context(sc, "Sunitra ki 300 ivvali"))
    assert "LIKELY NAMES IN THIS MESSAGE" in context["text"] and '"sunitra" -> Sunitha' in context["text"]
    # an exact mention is not a near miss, and short or unrelated words never are
    assert not await with_ctx(app, call.seller_id, lambda sc: near_names(sc, "Sunitha ki 300"))
    assert not await with_ctx(app, call.seller_id, lambda sc: near_names(sc, "repu market ki veltanu"))


async def test_kin_words_and_known_spellings_are_not_learned(app, call):
    async with app.db.seller_tx(call.seller_id) as conn:
        sunitha = await conn.fetchval("select id from entities where name = 'Sunitha'")
    assert not await with_ctx(app, call.seller_id, lambda sc: remember_heard(sc, "amma", sunitha))
    assert not await with_ctx(app, call.seller_id, lambda sc: remember_heard(sc, "Sunitha", sunitha))
    assert not await with_ctx(app, call.seller_id, lambda sc: remember_heard(sc, "12", sunitha))
    assert await with_ctx(app, call.seller_id, lambda sc: remember_heard(sc, "Sunitha akka", sunitha))
    async with app.db.seller_tx(call.seller_id) as conn:
        aliases = await conn.fetchval("select aliases from entities where id = $1", sunitha)
    assert "Sunitha akka" in aliases and "amma" not in aliases


async def test_the_owners_earlier_phrasing_comes_back_as_an_example(app, call):
    turn = (await call("turn_begin", text="Sunitha ki rendu kilo avakaya pampinchanu"))["turn_id"]
    await call("record_order", customer="Sunitha", lines=[{"item": "Avakaya", "qty": 2}], confidence=1.0, _turn=turn)
    examples = await with_ctx(app, call.seller_id, lambda sc: owner_examples(sc, "Sunitha ki moodu kilo avakaya pampinchanu"))
    assert examples and "rendu kilo avakaya" in examples[0] and "record_order(" in examples[0] and "customer=Sunitha" in examples[0]
    context = await with_ctx(app, call.seller_id, lambda sc: build_context(sc, "Sunitha ki moodu kilo avakaya pampinchanu"))
    assert "HOW THIS OWNER SAID SIMILAR THINGS BEFORE" in context["text"]
    # a different subject brings nothing back
    assert not await with_ctx(app, call.seller_id, lambda sc: owner_examples(sc, "gas cylinder book cheyali"))
    assert fold("Sunitha") == fold("Sunita")


async def test_a_relation_word_is_never_saved_as_a_person(app, call):
    refused = await call("remember_entity", kind="customer", name="Amma", confidence=1.0)
    assert refused["status"] == "invalid" and "relation word" in refused["problems"][0] and "remember_vocabulary" in refused["problems"][0]
    also = await call("remember_entity", kind="customer", name="bhaiya ji", confidence=1.0)
    assert also["status"] == "invalid"
    fine = await call("remember_entity", kind="customer", name="Amma Reddy", confidence=1.0)        # a real name that contains one
    assert fine["status"] == "done"
    async with app.db.seller_tx(call.seller_id) as conn:
        names = {r["name"] for r in await conn.fetch("select name from entities where kind = 'person'")}
    assert "Amma Reddy" in names and "Amma" not in names


async def test_the_clock_in_the_context_is_not_a_figure_the_records_showed(app, call):
    from mcp_server.policy import figures
    turn = (await call("turn_begin", text="Sunitha ki entha ivvali"))["turn_id"]
    # events are never updated, so the context this turn "saw" is a second context event, placed earlier
    text = "\n".join(["NOW: Monday 2026-11-09 12:50 (Asia/Kolkata).", "PRODUCTS:", "- [abc] Avakaya: ₹400/kg",
                      "REMINDERS AND TASKS DUE SOON:", "- call at 18:30"])
    async with app.db.admin_tx() as conn:
        await conn.execute(
            "insert into events (seller_id, channel, kind, actor, thread_key, parent_event_id, payload, occurred_at)"
            " select seller_id, channel, 'context', 'system', thread_key, id, $2, occurred_at - interval '1 second'"
            " from events where id = $1", turn, {"text": text})

    _, shown = await with_ctx(app, call.seller_id, figures, turn_id=turn)
    assert "400" in shown and "50" not in shown and "30" not in shown and "2026" not in shown


async def test_a_no_about_a_guessed_name_is_noted_and_acted_on_after_the_second(app, call):
    from mcp_server.learning import learn_from_rejection, rejected_spellings
    async with app.db.seller_tx(call.seller_id) as conn:
        sunitha = await conn.fetchval("select id from entities where name = 'Sunitha'")
    plan = {"party_id": str(sunitha), "amount_inr": 300}

    # the first no is only noted: the owner may have declined the amount, not the name
    noted = await with_ctx(app, call.seller_id, lambda sc: learn_from_rejection(sc, "record_money", {"counterparty": "Sunitra"}, plan))
    assert noted == ["Sunitra"]
    assert await with_ctx(app, call.seller_id, lambda sc: near_names(sc, "Sunitra ki 300 ivvali"))
    assert not await with_ctx(app, call.seller_id, rejected_spellings)

    # the second no about the same pair: "Sunitra" no longer points at Sunitha
    await with_ctx(app, call.seller_id, lambda sc: learn_from_rejection(sc, "record_money", {"counterparty": "Sunitra"}, plan))
    rejected = await with_ctx(app, call.seller_id, rejected_spellings)
    assert rejected == {str(sunitha): {"sunitra"}}
    assert not await with_ctx(app, call.seller_id, lambda sc: near_names(sc, "Sunitra ki 300 ivvali"))
    assert not any(m["name"] == "Sunitha" for m in
                   await with_ctx(app, call.seller_id, lambda sc: find_mentions(sc, "Sunitra ki 300 ivvali")))
    # the exact name still works, and the note never shows as an owner's word in the context
    assert [m["name"] for m in await with_ctx(app, call.seller_id, lambda sc: find_mentions(sc, "Sunitha ki 300"))][:1] == ["Sunitha"]
    context = await with_ctx(app, call.seller_id, lambda sc: build_context(sc, "Sunitra ki 300 ivvali"))
    assert "Sunitra" not in context["text"].split("OWNER'S WORDS:")[-1].split("\n")[0]

    # saying the right name is not a wrong guess: a no then teaches nothing
    assert not await with_ctx(app, call.seller_id, lambda sc: learn_from_rejection(sc, "record_money", {"counterparty": "Sunitha"}, plan))

    # a later confirmation of the same spelling clears the note
    assert await with_ctx(app, call.seller_id, lambda sc: remember_heard(sc, "Sunitra", sunitha))
    assert not await with_ctx(app, call.seller_id, rejected_spellings)


async def test_the_no_answer_to_a_confirmation_notes_the_guess(app, call):
    held = await call("record_money", direction="in", amount_inr=250, counterparty="Sunetha", confidence=0.6)
    assert held["status"] == "needs_confirmation"
    dropped = await call("confirm", proposal_id=held["proposal_id"], answer="no")
    assert dropped["status"] == "done"
    async with app.db.seller_tx(call.seller_id) as conn:
        row = await conn.fetchrow("select target_kind, miss_count, confirmed from vocabulary where phrase = 'Sunetha'")
    # the plan resolved "Sunetha" to somebody (Sunitha, by nearness) or to nobody; only a resolution is noted
    if dropped.get("noted"):
        assert dropped["noted"] == ["Sunetha"] and row["target_kind"] == "not_entity" and not row["confirmed"]
    else:
        assert row is None or row["target_kind"] == "not_entity"


async def test_a_language_margin_makes_the_assistant_ask_sooner(app, call):
    import dataclasses
    before = app.settings
    app.settings = dataclasses.replace(before, language_confidence_margin={"te": 0.15})
    try:
        held = await call("remember_entity", kind="customer", name="Margin Test", confidence=0.9)   # 0.9 >= 0.8, but not 0.95
        assert held["status"] == "needs_confirmation" and "not fully sure" in " ".join(held["why"])
        await call("confirm", proposal_id=held["proposal_id"], answer="no")
    finally:
        app.settings = before
    fine = await call("remember_entity", kind="customer", name="Margin Test", confidence=0.9)
    assert fine["status"] == "done"


async def test_an_english_name_heard_in_telugu_script_points_at_the_node(app, call):
    await call("remember_entity", kind="supplier", name="Ramesh Traders", confidence=1.0)
    # the whole name in Telugu script: "rames" is said exactly, so it is a plain mention, not a near miss
    mentions = await with_ctx(app, call.seller_id, lambda sc: find_mentions(sc, "రమేష్ ట్రేడర్స్ దగ్గర మామిడికాయ కొన్నాను"))
    assert any(m["name"] == "Ramesh Traders" for m in mentions)
    # only the English word, as the recogniser writes it: the same consonants point at the node, marked as heard
    near = await with_ctx(app, call.seller_id, lambda sc: near_names(sc, "ట్రేడర్స్ కి 500 ఇవ్వాలి"))
    assert any(n["name"] == "Ramesh Traders" and n["heard"] == "tredars" for n in near)
    mentions = await with_ctx(app, call.seller_id, lambda sc: find_mentions(sc, "ట్రేడర్స్ కి 500 ఇవ్వాలి"))
    assert any(m["name"] == "Ramesh Traders" and m.get("heard") == "tredars" for m in mentions)
    # the exact Telugu spelling of a Telugu name needs no nearness at all
    mentions = await with_ctx(app, call.seller_id, lambda sc: find_mentions(sc, "సునీతకి 300 ఇవ్వాలి"))
    assert mentions and mentions[0]["name"] == "Sunitha" and "heard" not in mentions[0]
