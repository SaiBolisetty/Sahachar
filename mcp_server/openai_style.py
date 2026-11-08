"""A chat model behind the OpenAI-style API (DeepSeek, and most hosts of open models), made to
look like the Google client the assistant was written against.

The assistant builds its requests with Google's types and reads Google's responses: contents
and parts, function calls, usage. Rather than write the assistant twice, this translates at
the edge. A Google-shaped request comes in, an OpenAI-style call goes out, and a Google-shaped
response comes back, so `client.aio.models.generate_content_stream(...)` means the same thing
whichever model answers. Which one answers is a setting (AI_PROVIDER), not a code path.

Only what the assistant uses is covered: text, tool calls and their results, images going in,
a JSON reply, streaming, and token counts including what was served from the provider's cache.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from types import SimpleNamespace
from typing import Any, AsyncIterator

import httpx
from google.genai import types

logger = logging.getLogger("brain.chat")
RETRY_ON = {408, 409, 425, 429, 500, 502, 503, 504}


class ChatError(RuntimeError):
    """The provider refused or failed. The message never carries the key."""


# ---------------------------------------------------------------------------
# Google-shaped request -> OpenAI-style request
# ---------------------------------------------------------------------------


def as_contents(contents: Any) -> list[types.Content]:
    """The few shapes the assistant passes: one string, a list of parts, or a conversation."""
    if isinstance(contents, str):
        return [types.Content(role="user", parts=[types.Part.from_text(text=contents)])]
    if isinstance(contents, types.Content):
        return [contents]
    items = list(contents or [])
    if items and all(isinstance(item, types.Part) for item in items):
        return [types.Content(role="user", parts=items)]
    return [types.Content(role="user", parts=[types.Part.from_text(text=item)]) if isinstance(item, str) else item
            for item in items]


def system_text(config: Any) -> str:
    system = getattr(config, "system_instruction", None) if config is not None else None
    if system is None or isinstance(system, str):
        return system or ""
    return "".join(p.text or "" for p in getattr(system, "parts", None) or [])


def to_messages(contents: Any, system: str = "") -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
    waiting: list[str] = []         # tool calls the model made that have not been answered yet, in order
    made = 0
    for content in as_contents(contents):
        parts = content.parts or []
        calls = [p.function_call for p in parts if p.function_call]
        answers = [p.function_response for p in parts if p.function_response]
        text = "".join(p.text for p in parts if p.text and not p.thought)
        images = [p.inline_data for p in parts
                  if p.inline_data and (p.inline_data.mime_type or "").startswith("image/")]
        if calls:
            tool_calls = []
            for call in calls:
                made += 1
                call_id = call.id or f"call_{made}"
                waiting.append(call_id)
                tool_calls.append({"id": call_id, "type": "function", "function": {
                    "name": call.name, "arguments": json.dumps(dict(call.args or {}), ensure_ascii=False, default=str)}})
            messages.append({"role": "assistant", "content": text or None, "tool_calls": tool_calls})
        elif answers:
            for answer in answers:
                # Answers come back in the order the calls were made. An id that matches is used; otherwise the next waiting one.
                call_id = answer.id if answer.id in waiting else (waiting[0] if waiting else answer.id or "call_0")
                if call_id in waiting:
                    waiting.remove(call_id)
                messages.append({"role": "tool", "tool_call_id": call_id,
                                 "content": json.dumps(answer.response, ensure_ascii=False, default=str)})
        elif content.role == "model":
            if text:
                messages.append({"role": "assistant", "content": text})
        elif images:
            body: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
            body += [{"type": "image_url", "image_url": {
                "url": f"data:{image.mime_type};base64,{base64.b64encode(image.data).decode()}"}} for image in images]
            messages.append({"role": "user", "content": body})
        elif text:
            messages.append({"role": "user", "content": text})
    return messages


def to_tools(config: Any) -> list[dict[str, Any]]:
    tools = []
    for tool in (getattr(config, "tools", None) or []) if config is not None else []:
        for declared in getattr(tool, "function_declarations", None) or []:
            schema = declared.parameters_json_schema
            if schema is None and declared.parameters is not None:
                schema = declared.parameters.model_dump(exclude_none=True)
            tools.append({"type": "function", "function": {
                "name": declared.name, "description": declared.description or "",
                "parameters": schema or {"type": "object", "properties": {}}}})
    return tools


def tools_closed(config: Any) -> bool:
    """True when the assistant asked for a plain reply with no further tool calls."""
    mode = getattr(getattr(getattr(config, "tool_config", None), "function_calling_config", None), "mode", None)
    return str(getattr(mode, "value", mode) or "").upper().endswith("NONE")


def to_body(model: str, contents: Any, config: Any, stream: bool) -> dict[str, Any]:
    system = system_text(config)
    body: dict[str, Any] = {"model": model, "stream": stream}
    if config is not None and getattr(config, "response_mime_type", None) == "application/json":
        shape = getattr(config, "response_schema", None)
        if shape is not None and not isinstance(shape, dict):
            shape = shape.model_dump(exclude_none=True)
        system += "\n\nReply with one JSON object and nothing else." + (
            "\nIt must match this JSON schema:\n" + json.dumps(shape, ensure_ascii=False) if shape else "")
        body["response_format"] = {"type": "json_object"}
    body["messages"] = to_messages(contents, system)
    tools = to_tools(config)
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "none" if tools_closed(config) else "auto"
    if config is not None and getattr(config, "temperature", None) is not None:
        body["temperature"] = config.temperature
    if config is not None and getattr(config, "max_output_tokens", None):
        body["max_tokens"] = config.max_output_tokens
    if stream:
        body["stream_options"] = {"include_usage": True}
    return body


# ---------------------------------------------------------------------------
# OpenAI-style response -> Google-shaped response
# ---------------------------------------------------------------------------


def usage_of(usage: dict[str, Any] | None) -> types.GenerateContentResponseUsageMetadata | None:
    if not usage:
        return None
    # What the provider read from its own cache is billed at a small fraction of the input price.
    cached = usage.get("prompt_cache_hit_tokens") or (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return types.GenerateContentResponseUsageMetadata(
        prompt_token_count=usage.get("prompt_tokens") or 0, candidates_token_count=usage.get("completion_tokens") or 0,
        cached_content_token_count=cached, total_token_count=usage.get("total_tokens"))


def response_of(parts: list[types.Part], usage: dict[str, Any] | None = None) -> types.GenerateContentResponse:
    candidates = [types.Candidate(content=types.Content(role="model", parts=parts))] if parts else []
    return types.GenerateContentResponse(candidates=candidates, usage_metadata=usage_of(usage))


def call_part(call_id: str | None, name: str, arguments: str | dict[str, Any] | None) -> types.Part:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except ValueError:
            logger.warning("the model's arguments for %s were not JSON; calling it with none", name)
            arguments = {}
    return types.Part(function_call=types.FunctionCall(
        id=call_id or f"call_{uuid.uuid4().hex[:12]}", name=name, args=arguments if isinstance(arguments, dict) else {}))


# ---------------------------------------------------------------------------
# The client
# ---------------------------------------------------------------------------


class _Models:
    def __init__(self, owner: "OpenAIStyleClient") -> None:
        self._owner = owner

    async def generate_content(self, *, model: str | None = None, contents: Any, config: Any = None) -> Any:
        owner = self._owner
        response = await owner.send(to_body(model or owner.model, contents, config, stream=False), stream=False)
        try:
            data = response.json()
        finally:
            await response.aclose()
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        parts = [types.Part.from_text(text=message["content"])] if message.get("content") else []
        parts += [call_part(c.get("id"), (c.get("function") or {}).get("name") or "", (c.get("function") or {}).get("arguments"))
                  for c in message.get("tool_calls") or []]
        return response_of(parts, data.get("usage"))

    async def generate_content_stream(self, *, model: str | None = None, contents: Any, config: Any = None) -> Any:
        owner = self._owner
        return owner.stream(to_body(model or owner.model, contents, config, stream=True))

    async def count_tokens(self, *, model: str | None = None, contents: Any = None) -> Any:
        """The assistant calls this only to open the connection before a message. It costs nothing here."""
        try:
            await self._owner.http.get("/models", timeout=6)
        except httpx.HTTPError:
            pass
        return SimpleNamespace(total_tokens=len(str(contents or "")) // 4)


class OpenAIStyleClient:
    """`client.aio.models.*`, as the assistant expects, over POST {base_url}/chat/completions."""

    def __init__(self, base_url: str, api_key: str, model: str, *, transport: Any = None, attempts: int = 3,
                 reasoning_effort: str | None = None) -> None:
        base = base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        self.model, self.attempts = model, attempts
        # A model that reasons before it answers is slower for it. The provider's default applies when this is None.
        self.reasoning_effort = reasoning_effort
        # Connections are kept for four minutes, as with the Google client, so a message sent a
        # little after the last one does not pay for a new handshake.
        self.http = httpx.AsyncClient(
            base_url=base, headers={"Authorization": f"Bearer {api_key}"}, transport=transport,
            timeout=httpx.Timeout(90.0, connect=10.0),
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=20, keepalive_expiry=240))
        self.aio = SimpleNamespace(models=_Models(self))

    async def send(self, body: dict[str, Any], stream: bool) -> httpx.Response:
        """One request, tried again on a busy moment or a passing server error."""
        if self.reasoning_effort:
            body = {**body, "reasoning_effort": self.reasoning_effort}
        problem = "no answer"
        for attempt in range(self.attempts):
            if attempt:
                await asyncio.sleep(min(0.7 * 2 ** (attempt - 1), 6.0))
            try:
                response = await self.http.send(self.http.build_request("POST", "/chat/completions", json=body), stream=stream)
            except httpx.HTTPError as e:
                problem = type(e).__name__
                continue
            if response.status_code < 400:
                return response
            text = (await response.aread()).decode("utf-8", "replace")[:300]
            await response.aclose()
            problem = f"{response.status_code} {text}"
            if response.status_code not in RETRY_ON:
                break
        raise ChatError(problem)

    async def stream(self, body: dict[str, Any]) -> AsyncIterator[types.GenerateContentResponse]:
        """Text as it is written, then the tool calls (which arrive in pieces) and the token counts."""
        response = await self.send(body, stream=True)
        calls: dict[int, dict[str, Any]] = {}
        usage = None
        try:
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                event = json.loads(data)
                usage = event.get("usage") or usage
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        yield response_of([types.Part.from_text(text=delta["content"])])
                    for piece in delta.get("tool_calls") or []:
                        slot = calls.setdefault(piece.get("index", 0), {"id": None, "name": "", "arguments": ""})
                        slot["id"] = piece.get("id") or slot["id"]
                        function = piece.get("function") or {}
                        if function.get("name") and not slot["name"].endswith(function["name"]):
                            slot["name"] += function["name"]
                        slot["arguments"] += function.get("arguments") or ""
        finally:
            await response.aclose()
        parts = [call_part(slot["id"], slot["name"], slot["arguments"]) for _, slot in sorted(calls.items())]
        if parts or usage:
            yield response_of(parts, usage)

    async def close(self) -> None:
        await self.http.aclose()
