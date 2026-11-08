"""Looking something up on the web: what comes back, what may not be asked, what it costs,
and that a figure found on the web is never treated as the owner's own."""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest

from channels.agent import Agent, for_model
from tests.conftest import Caller, make_seller, purge_seller
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
CHIP = '<style>.c{font-size:14px;height:400px}</style><a href="https://www.google.com/search?q=x">x</a>'


class Web:
    """Stands in for Gemini with Google Search grounding."""

    def __init__(self, answer: str, sources: tuple = (("taxguru.in", "https://redirect.example/1"),),
                 queries: tuple = ("gst limit goods india",), fail: bool = False) -> None:
        self.answer, self.sources, self.queries, self.fail = answer, sources, queries, fail
        self.asked: list[dict[str, Any]] = []
        self.aio = SimpleNamespace(models=self)

    async def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
        self.asked.append({"contents": contents, "config": config})
        if self.fail:
            raise TimeoutError("no answer")
        ground = SimpleNamespace(
            grounding_chunks=[SimpleNamespace(web=SimpleNamespace(title=t, uri=u)) for t, u in self.sources],
            web_search_queries=list(self.queries) if self.sources else [],
            search_entry_point=SimpleNamespace(rendered_content=CHIP) if self.sources else None)
        return SimpleNamespace(
            text=self.answer, candidates=[SimpleNamespace(grounding_metadata=ground)],
            usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=80, thoughts_token_count=0))


async def test_an_answer_comes_back_with_where_it_is_from(app, call, monkeypatch):
    web = Web("The GST limit for goods is **₹40 lakh** in most states.\n* ₹20 lakh in special category states.")
    monkeypatch.setattr(app, "genai", web)
    res = await call("look_up", question="GST registration turnover limit for goods in Telangana in 2026")
    assert res["status"] == "ok" and res["from_the_web"] and res["sources"] == ["taxguru.in"]
    assert res["answer"] == "The GST limit for goods is ₹40 lakh in most states.\n₹20 lakh in special category states."
    shown = res["_display"]
    assert shown["links"] == [{"title": "taxguru.in", "url": "https://redirect.example/1"}] and shown["suggestions_html"] == CHIP
    assert shown["cost_inr"] > 1                                    # a search is billed per request
    asked = web.asked[0]
    assert asked["config"].tools[0].google_search is not None and "Today is" in asked["contents"]
    assert "_display" not in for_model(res)                         # markup is for the screen, not the model


async def test_the_owners_people_and_phone_numbers_stay_out_of_a_search(app, call, monkeypatch):
    web = Web("unused")
    monkeypatch.setattr(app, "genai", web)
    await call("remember_entity", kind="customer", name="Lakshmi")
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    named = await call("look_up", question="what does Lakshmi usually pay for mango pickle")
    assert named["status"] == "invalid" and "Leave Lakshmi out" in named["problems"][0]
    phone = await call("look_up", question="who owns the number 98123 45678 in Hyderabad")
    assert phone["status"] == "invalid" and "phone numbers" in phone["problems"][0]
    assert web.asked == []                                          # nothing left the building
    assert (await call("look_up", question="retail price of Avakaya pickle per kg in Hyderabad"))["status"] == "ok"


async def test_switched_off_or_over_the_limit_it_says_so(app, brain, call, monkeypatch):
    monkeypatch.setattr(app, "genai", Web("Sankranti is on 14 January 2027."))
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, web_lookup_daily_limit=3))
    statuses = [(await call("look_up", question=f"when is Sankranti in 2027, try {n}"))["status"] for n in range(3)]
    assert statuses == ["ok", "invalid", "invalid"]                 # two lookups were already made above
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, web_lookup=False))
    off = await call("look_up", question="when is Ugadi in 2027 in Telangana")
    assert off["status"] == "invalid" and "switched off" in off["problems"][0]
    names = [d.name for d in (await Agent(app.settings, brain, FakeGenai([])).declarations()).function_declarations]
    assert "look_up" not in names and "recall" in names             # the model is not even offered it


async def test_no_source_means_general_knowledge_and_a_failure_is_not_fatal(app, brain, monkeypatch):
    seller = await make_seller(brain)
    fresh = Caller(brain, seller)
    try:
        monkeypatch.setattr(app, "genai", Web("Probably around ₹120.", sources=()))
        bare = await fresh("look_up", question="wholesale price of raw mango per kg today")
        assert bare["status"] == "ok" and not bare["from_the_web"] and "general knowledge" in bare["note"]
        monkeypatch.setattr(app, "genai", Web("", fail=True))
        failed = await fresh("look_up", question="wholesale price of raw mango per kg today")
        assert failed["status"] == "invalid" and "may not be current" in failed["problems"][0]
    finally:
        await purge_seller(app, seller)


async def test_a_figure_from_the_web_is_said_with_its_source_but_never_saved_unasked(app, brain, monkeypatch):
    seller = await make_seller(brain)
    try:
        monkeypatch.setattr(app, "genai", Web("Raw mango is ₹120 per kg wholesale in Hyderabad this week."))
        agent = Agent(app.settings, brain, FakeGenai([
            use("look_up", question="wholesale price of raw mango per kg in Hyderabad this week"),
            use("set_item", name="Raw mango", price_inr=120, unit="kg", confidence=0.99),
            say("Web search prakaram raw mango ₹120 per kg. Ee price save cheyyana?")]))
        result = await agent.run_turn(seller, "mango rate entha undi ippudu, ade rate pettu", channel="test")
        assert result["reply"].startswith("Web search prakaram raw mango ₹120")      # may be said: it was looked up
        assert result["sources"]["links"][0]["title"] == "taxguru.in" and result["sources"]["as_of"]
        [asked] = result["confirmations"]                                            # may not be saved unasked
        assert "did not give me the figure ₹120" in " ".join(asked["why"])
        sent_back = agent.genai.models.calls[1]["contents"][-1].parts[0].function_response.response
        assert "_display" not in sent_back and sent_back["sources"] == ["taxguru.in"]

        # A number that exists only in Google's markup (height:400px) is not a known figure.
        agent = Agent(app.settings, brain, FakeGenai([
            use("look_up", question="wholesale price of raw mango per kg in Hyderabad now"),
            say("Mango ₹400 per kg."), say("Mango ₹120 per kg ani web lo undi.")]))
        result = await agent.run_turn(seller, "mango rate entha", channel="test")
        assert result["guard"]["invented_amounts"] == ["400"] and "₹120" in result["reply"]
    finally:
        await purge_seller(app, seller)
