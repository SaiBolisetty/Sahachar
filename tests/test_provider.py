"""Which chat model answers is a setting. These check the adapter for the OpenAI-style API
(DeepSeek and the like) against a scripted stand-in for the provider: nothing here calls a real
model or costs anything."""
from __future__ import annotations

import dataclasses
import json

import httpx
import pytest
from google.genai import types

from channels.agent import Agent
from mcp_server.openai_style import ChatError, OpenAIStyleClient, to_messages
from mcp_server.state import make_chat_client

pytestmark = pytest.mark.asyncio(loop_scope="session")
KEY = "test-key-not-a-real-one"


class Provider:
    """Stands in for the provider: answers each request with the next scripted reply and keeps what was asked."""

    def __init__(self, *replies) -> None:
        self.replies, self.asked = list(replies), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {KEY}"
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        self.asked.append(body)
        reply = self.replies.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply, text="not now")
        if body["stream"]:
            lines = "".join(f"data: {json.dumps(event)}\n\n" for event in reply) + "data: [DONE]\n\n"
            return httpx.Response(200, content=lines.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=reply)


def client_for(provider: Provider) -> OpenAIStyleClient:
    return OpenAIStyleClient("https://host.test/v1/", KEY, "deepseek-test", transport=httpx.MockTransport(provider))


def said(text: str, **usage) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}}], "usage": usage or None}


def delta(**fields) -> dict:
    return {"choices": [{"delta": fields}]}


TOOL = types.Tool(function_declarations=[types.FunctionDeclaration(
    name="remember_entity", description="Save a person or thing.",
    parameters_json_schema={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})])


async def test_a_conversation_goes_out_in_their_shape_and_comes_back_in_ours():
    provider = Provider(said("Namaste", prompt_tokens=100, completion_tokens=5, prompt_cache_hit_tokens=80))
    contents = [
        types.Content(role="user", parts=[types.Part.from_text(text="Lakshmi ane customer undi")]),
        types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(
            id="call_a", name="remember_entity", args={"name": "Lakshmi"}))]),
        types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(
            id="call_a", name="remember_entity", response={"status": "done"}))]),
    ]
    config = types.GenerateContentConfig(system_instruction="Be brief.", tools=[TOOL], temperature=0.2, max_output_tokens=300)
    answer = await client_for(provider).aio.models.generate_content(model="deepseek-test", contents=contents, config=config)

    asked = provider.asked[0]
    assert asked["model"] == "deepseek-test" and asked["stream"] is False and asked["max_tokens"] == 300
    assert [m["role"] for m in asked["messages"]] == ["system", "user", "assistant", "tool"]
    call = asked["messages"][2]["tool_calls"][0]
    assert call["id"] == "call_a" and json.loads(call["function"]["arguments"]) == {"name": "Lakshmi"}
    assert asked["messages"][3] == {"role": "tool", "tool_call_id": "call_a", "content": '{"status": "done"}'}
    assert asked["tools"][0]["function"]["parameters"]["required"] == ["name"] and asked["tool_choice"] == "auto"

    assert answer.text == "Namaste"
    used = answer.usage_metadata
    assert (used.prompt_token_count, used.candidates_token_count, used.cached_content_token_count) == (100, 5, 80)


async def test_answers_without_ids_go_to_the_calls_in_order():
    made = types.Content(role="model", parts=[
        types.Part(function_call=types.FunctionCall(name="a", args={})), types.Part(function_call=types.FunctionCall(name="b", args={}))])
    back = types.Content(role="user", parts=[
        types.Part(function_response=types.FunctionResponse(name="a", response={"n": 1})),
        types.Part(function_response=types.FunctionResponse(name="b", response={"n": 2}))])
    messages = to_messages([made, back])
    assert [c["id"] for c in messages[0]["tool_calls"]] == [m["tool_call_id"] for m in messages[1:]] == ["call_1", "call_2"]


async def test_a_reply_is_read_while_it_is_written_and_tool_calls_arrive_in_pieces():
    provider = Provider([
        delta(content="Nama"), delta(content="ste\n"),
        delta(tool_calls=[{"index": 0, "id": "call_x", "function": {"name": "remember_entity", "arguments": '{"name": "La'}}]),
        delta(tool_calls=[{"index": 0, "function": {"arguments": 'kshmi"}'}}]),
        {"choices": [], "usage": {"prompt_tokens": 9000, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 8500}}},
    ])
    stream = await client_for(provider).aio.models.generate_content_stream(
        model="deepseek-test", contents="hello", config=types.GenerateContentConfig(tools=[TOOL]))
    chunks = [chunk async for chunk in stream]
    assert [c.candidates[0].content.parts[0].text for c in chunks[:2]] == ["Nama", "ste\n"]     # as they come
    call = chunks[-1].candidates[0].content.parts[0].function_call
    assert (call.id, call.name, dict(call.args)) == ("call_x", "remember_entity", {"name": "Lakshmi"})
    assert chunks[-1].usage_metadata.cached_content_token_count == 8500
    assert provider.asked[0]["stream_options"] == {"include_usage": True}


async def test_a_plain_reply_is_asked_for_by_closing_the_tools():
    provider = Provider(said("ok"))
    closed = types.GenerateContentConfig(tools=[TOOL], tool_config=types.ToolConfig(
        function_calling_config=types.FunctionCallingConfig(mode="NONE")))
    await client_for(provider).aio.models.generate_content(contents="hello", config=closed)
    assert provider.asked[0]["tool_choice"] == "none" and provider.asked[0]["model"] == "deepseek-test"
    assert "reasoning_effort" not in provider.asked[0]                              # the provider's own default
    quick = Provider(said("ok"))
    thinking_less = OpenAIStyleClient("https://host.test/v1", KEY, "deepseek-test", transport=httpx.MockTransport(quick),
                                      reasoning_effort="low")
    await thinking_less.aio.models.generate_content(contents="hello")
    assert quick.asked[0]["reasoning_effort"] == "low"


async def test_a_json_reply_and_a_photo():
    provider = Provider(said('{"facts": []}'), said("A bill for 400 rupees."))
    models = client_for(provider).aio.models
    shape = {"type": "object", "required": ["facts"], "properties": {"facts": {"type": "array"}}}
    noticed = await models.generate_content(contents="x", config=types.GenerateContentConfig(
        system_instruction="Find facts.", response_mime_type="application/json", response_schema=shape))
    assert json.loads(noticed.text) == {"facts": []}
    asked = provider.asked[0]
    assert asked["response_format"] == {"type": "json_object"} and '"required": ["facts"]' in asked["messages"][0]["content"]

    await models.generate_content(contents=[types.Part.from_bytes(data=b"\x89PNG-bytes", mime_type="image/png"),
                                            types.Part.from_text(text="Read this photo.")])
    seen = provider.asked[1]["messages"][0]["content"]
    assert seen[0] == {"type": "text", "text": "Read this photo."}
    assert seen[1]["image_url"]["url"].startswith("data:image/png;base64,")


async def test_a_busy_moment_is_tried_again_and_a_refusal_is_not(monkeypatch):
    async def no_wait(_seconds: float) -> None:
        return None
    monkeypatch.setattr("mcp_server.openai_style.asyncio.sleep", no_wait)
    busy = Provider(429, 503, said("there"))
    assert (await client_for(busy).aio.models.generate_content(contents="hello")).text == "there" and len(busy.asked) == 3
    refused = Provider(401)
    with pytest.raises(ChatError) as problem:
        await client_for(refused).aio.models.generate_content(contents="hello")
    assert len(refused.asked) == 1 and "401" in str(problem.value) and KEY not in str(problem.value)


async def test_the_assistant_runs_a_whole_turn_on_it(app, brain, seller):
    provider = Provider(
        [delta(tool_calls=[{"index": 0, "id": "call_1", "function": {
            "name": "remember_entity", "arguments": '{"name": "Deep Lakshmi", "kind": "customer", "confidence": 1.0}'}}]),
         {"choices": [], "usage": {"prompt_tokens": 9000, "completion_tokens": 20, "prompt_cache_hit_tokens": 0}}],
        [delta(content="Lakshmi ni save chesanu.\n"),
         {"choices": [], "usage": {"prompt_tokens": 9200, "completion_tokens": 12, "prompt_cache_hit_tokens": 9000}}],
    )
    settings = dataclasses.replace(app.settings, ai_provider="deepseek", gemini_model="deepseek-test", memory_pass=False,
                                   price_in_usd_per_mtok=0.10, price_out_usd_per_mtok=0.35, price_cached_in_usd_per_mtok=0.003)
    agent = Agent(settings, brain, client_for(provider))
    result = await agent.run_turn(seller, "Lakshmi ane customer undi", channel="test")

    assert result["reply"] == "Lakshmi ni save chesanu." and [s["tool"] for s in result["steps"]] == ["remember_entity"]
    assert result["steps"][0]["status"] == "done"
    second = provider.asked[1]["messages"]
    assert second[-2]["tool_calls"][0]["id"] == second[-1]["tool_call_id"] == "call_1"      # the result goes back to its call
    assert json.loads(second[-1]["content"])["status"] == "done"
    assert provider.asked[0]["messages"][0]["role"] == "system" and len(provider.asked[0]["tools"]) > 20
    used = result["usage"]
    assert (used["tokens_in"], used["tokens_out"], used["tokens_cached"], used["llm_calls"]) == (18200, 32, 9000, 2)


async def test_what_was_read_from_the_cache_is_charged_at_its_own_rate(app):
    s = dataclasses.replace(app.settings, price_in_usd_per_mtok=0.10, price_out_usd_per_mtok=0.35,
                            price_cached_in_usd_per_mtok=0.003)
    assert s.chat_cost_usd(1_000_000, 0) == pytest.approx(0.10)
    assert s.chat_cost_usd(1_000_000, 0, cached=1_000_000) == pytest.approx(0.003)
    assert s.chat_cost_usd(18_200, 32, cached=9_000) == pytest.approx((9_200 * 0.10 + 9_000 * 0.003 + 32 * 0.35) / 1e6)
    assert s.chat_cost_usd(100, 0, cached=500) == pytest.approx(100 * 0.003 / 1e6)     # never more cached than was sent


async def test_the_setting_decides_which_model_answers(app):
    google = dataclasses.replace(app.settings, ai_provider="google")
    assert not isinstance(make_chat_client(google), OpenAIStyleClient)
    half = dataclasses.replace(app.settings, ai_provider="deepseek", deepseek_api_key=KEY, deepseek_base_url=None,
                               deepseek_model="deepseek-test")
    assert half.chat_ready is False and make_chat_client(half) is None             # no address: not ready, and it says so
    whole = dataclasses.replace(half, deepseek_base_url="https://host.test/v1")
    chosen = make_chat_client(whole)
    assert whole.chat_ready is True and isinstance(chosen, OpenAIStyleClient) and chosen.model == "deepseek-test"
    await chosen.close()
