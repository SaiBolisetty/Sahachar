"""Photos: a reading pass turns the picture into text, the usual assistant works from that,
and nothing read from a photo is saved until the owner says yes."""
from __future__ import annotations

import httpx
import pytest

from channels.agent import PHOTO_MARK, PHOTO_UNREADABLE, Agent
from channels.web.app import create_app
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 600
BILL = "A supplier bill.\nRamesh Traders\nMango 10 kg 1200\nTotal 1200\nPaid, 5 Nov"


async def photo_turn(app, brain, seller, script, reading=BILL, caption="idi save chey"):
    events: list[dict] = []

    async def on_event(event: dict) -> None:
        events.append(event)

    agent = Agent(app.settings, brain, FakeGenai(script, plain=[reading]))
    result = await agent.run_turn(seller, caption, channel="test", image=(JPEG, "image/jpeg"), on_event=on_event)
    return result, events, agent


async def test_the_photo_is_read_and_the_assistant_works_from_the_reading(app, brain, seller):
    result, events, agent = await photo_turn(app, brain, seller, [say("Ramesh Traders bill, ₹1,200. Save cheyyana?")])
    assert events[0] == {"type": "read", "text": BILL}                # shown to the owner straight away
    assert result["text"] == "idi save chey" and result["photo"] == BILL
    reader = agent.genai.models.plain_calls[0]
    assert reader["contents"][0].inline_data.data == JPEG and "only reading" in reader["config"].system_instruction
    first = agent.genai.models.calls[0]["contents"][0]
    assert first.parts[0].inline_data.mime_type == "image/jpeg"       # the assistant sees the picture too
    assert PHOTO_MARK in first.parts[1].text and "Mango 10 kg 1200" in first.parts[1].text
    assert result["reply"] == "Ramesh Traders bill, ₹1,200. Save cheyyana?"   # 1200 is known: it was read
    trace = await brain.call("inspect_turn", {"turn_id": result["turn_id"]}, seller_id=seller)
    assert "Mango 10 kg 1200" in str(trace)                           # the reading is kept; the photo is not


async def test_nothing_from_a_photo_is_saved_without_the_owners_yes(app, brain, seller):
    script = [use("record_money", direction="out", amount_inr=1200, counterparty="Ramesh Traders",
                  counterparty_kind="shop", category="purchase", confidence=0.99),
              say("Ramesh Traders ki ₹1,200 ichinattu save cheyyana?")]
    result, _, _ = await photo_turn(app, brain, seller, script)
    [asked] = result["confirmations"]
    assert "I read this from a photo" in " ".join(asked["why"])
    assert "did not give me the figure" not in " ".join(asked["why"])   # the figure was in the photo
    graph = await brain.call("inspect_graph", {}, seller_id=seller)
    assert "Ramesh Traders" not in [n["name"] for n in graph["nodes"]]
    done = await brain.call("confirm", {"proposal_id": asked["proposal_id"], "answer": "yes"}, seller_id=seller)
    assert done["status"] == "done"
    sales = await brain.call("compute", {"kind": "sales_summary"}, seller_id=seller)
    assert float(sales["money_paid_out_inr"]) == 1200


async def test_text_inside_a_photo_does_not_change_how_the_owner_is_answered(app, brain, seller):
    reading = "ఒక చేతిరాత ఆర్డర్ జాబితా.\nలక్ష్మి (Lakshmi) - ఆవకాయ 2 కేజీలు"
    _, _, agent = await photo_turn(app, brain, seller, [say("Lakshmi gari order kanipinchindi.")], reading=reading)
    asked = agent.genai.models.calls[0]["contents"][0].parts[1].text
    assert "The owner wrote in Latin letters" in asked                # the caption decides, not the photo


async def test_a_photo_with_no_caption_is_answered_the_way_the_owner_last_wrote(app, brain, seller):
    agent = Agent(app.settings, brain, FakeGenai([say("సరే.")]))
    await agent.run_turn(seller, "ఎవరు ఎంత ఇవ్వాలి?", channel="photo-test")
    agent = Agent(app.settings, brain, FakeGenai([say("బిల్ చూశాను.")], plain=[BILL]))
    result = await agent.run_turn(seller, "", channel="photo-test", image=(JPEG, "image/jpeg"))
    assert "Reply in Telugu script" in agent.genai.models.calls[0]["contents"][0].parts[1].text
    assert result["reply"] == "బిల్ చూశాను." and result["text"] == ""


async def test_a_photo_that_cannot_be_read_is_said_to_be_unreadable(app, brain, seller):
    result, events, agent = await photo_turn(app, brain, seller, [say("Photo clear ga ledu, inkosari pampandi.")], reading="")
    assert events[0]["text"] == PHOTO_UNREADABLE and result["photo"] == PHOTO_UNREADABLE
    assert PHOTO_UNREADABLE in agent.genai.models.calls[0]["contents"][0].parts[1].text


async def test_the_console_takes_a_photo_and_refuses_what_is_not_one(app, brain, seller):
    fake = FakeGenai([say("Bill chusanu.")], plain=[BILL])
    web = create_app(app.settings, brain, genai_client=fake, run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as http:
            post = lambda name, data, kind: http.post("/api/photo/stream", data={"seller_id": seller, "text": "chudu"},
                                                      files={"image": (name, data, kind)})
            assert (await post("a.pdf", JPEG, "application/pdf")).status_code == 400
            assert (await post("a.jpg", b"tiny", "image/jpeg")).status_code == 400
            assert (await post("a.jpg", b"x" * 8_000_001, "image/jpeg")).status_code == 400
            ok = await post("a.jpg", JPEG, "image/jpeg")
            assert ok.status_code == 200 and '"type": "read"' in ok.text and '"type": "final"' in ok.text
