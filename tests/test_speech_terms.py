"""Speech hints: the recogniser is told this owner's names, and the client sends them the way Sarvam
takes them. No model or speech API is called: the HTTP layer is a fake."""
from __future__ import annotations

import dataclasses
import json

import httpx
import pytest

from channels.speech import Speech

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_the_owners_names_are_the_terms_to_listen_for(app, call):
    await call("remember_entity", kind="customer", name="Sunitha", phone="98123 00001", confidence=1.0)
    await call("remember_entity", kind="supplier", name="Ramesh Traders", confidence=1.0)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("remember_vocabulary", phrase="Soneeta", means="Sunitha", confidence=1.0)

    terms = (await call("speech_terms"))["terms"]
    assert "Sunitha" in terms and "Ramesh Traders" in terms and "Avakaya" in terms
    assert "Soneeta" in terms                                   # a spelling the owner confirmed
    assert terms.index("Avakaya") < terms.index("Sunitha")      # products before people
    assert len(terms) <= 50 and all(3 <= len(t) <= 64 for t in terms)
    assert not any(t.lower() in ("amma", "akka") for t in terms)


async def test_a_kin_word_or_an_id_is_never_a_term(app, call):
    # "Amma" cannot be saved as a person (the tool refuses), so the only way in would be an alias
    async with app.db.seller_tx(call.seller_id) as conn:
        await conn.execute("update entities set aliases = array_append(aliases, 'amma') where name = 'Sunitha'")
    terms = (await call("speech_terms"))["terms"]
    assert "amma" not in [t.lower() for t in terms]


async def test_the_client_sends_keyterms_only_to_a_model_that_takes_them(app):
    seen: list[dict] = []

    async def fake(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8", "replace")
        seen.append({"has_keyterms": 'name="keyterms"' in body, "body": body})
        return httpx.Response(200, json={"transcript": "Sunitha ki 300", "language_code": "te-IN", "request_id": "r1"})

    speech = Speech(dataclasses.replace(app.settings, sarvam_api_key="test-key", stt_model="saaras:v4"))
    speech._http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    heard = await speech.transcribe(b"RIFF....", "a.webm", "audio/webm", "te", seconds=2.0,
                                    keyterms=["Sunitha", "Avakaya", " ", "x" * 80] + [f"n{i}" for i in range(60)])
    assert heard["text"] == "Sunitha ki 300" and heard["keyterms"] == 50
    assert seen[-1]["has_keyterms"]
    sent = seen[-1]["body"]
    start = sent.index('name="keyterms"')
    chunk = sent[start:]
    first_line = chunk.split("\r\n\r\n", 1)[1].split("\r\n", 1)[0]
    terms = json.loads(first_line)
    assert terms[:2] == ["Sunitha", "Avakaya"] and len(terms) == 50 and all(len(t) <= 64 for t in terms)

    # an older model gets no keyterms field at all
    older = Speech(dataclasses.replace(app.settings, sarvam_api_key="test-key", stt_model="saarika:v2.5"))
    older._http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    heard = await older.transcribe(b"RIFF....", "a.webm", "audio/webm", "te", keyterms=["Sunitha"])
    assert heard["keyterms"] == 0 and not seen[-1]["has_keyterms"]
    await speech.close()
    await older.close()
