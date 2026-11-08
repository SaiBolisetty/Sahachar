"""A scripted stand-in for the model, so the assistant's loop can be tested without Vertex.

script = [reply, reply, ...]: one entry per model call, in order. Build entries with
say("line one\n", "line two") for text that arrives in chunks and use("tool", arg=1) for a
tool call. Entries can be joined: say("Saving.\n") + use("remember_entity", name="Lakshmi").
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from google.genai import types


def say(*chunks: str) -> list[list[types.Part]]:
    return [[types.Part.from_text(text=c)] for c in chunks]


def use(tool: str, **args: Any) -> list[list[types.Part]]:
    return [[types.Part(function_call=types.FunctionCall(name=tool, args=args))]]


class FakeModels:
    def __init__(self, script: list[list[list[types.Part]]], plain: list[str] | None = None) -> None:
        self.script, self.plain = list(script), list(plain or [])
        self.calls: list[dict[str, Any]] = []
        self.plain_calls: list[dict[str, Any]] = []

    async def generate_content_stream(self, *, model: str, contents: Any, config: Any = None) -> Any:
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        chunks = self.script.pop(0)

        async def stream() -> Any:
            for parts in chunks:
                yield SimpleNamespace(usage_metadata=None, candidates=[
                    SimpleNamespace(content=SimpleNamespace(parts=parts), grounding_metadata=None)])
        return stream()

    async def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
        """One-shot calls: reading a photo, the background memory pass, a web lookup."""
        self.plain_calls.append({"model": model, "contents": contents, "config": config})
        text = self.plain.pop(0) if self.plain else ""
        return SimpleNamespace(text=text, usage_metadata=None, candidates=[
            SimpleNamespace(content=SimpleNamespace(parts=[types.Part.from_text(text=text)]), grounding_metadata=None)])

    async def count_tokens(self, **_: Any) -> Any:
        return SimpleNamespace(total_tokens=1)


class FakeGenai:
    def __init__(self, script: list[list[list[types.Part]]], plain: list[str] | None = None) -> None:
        self.models = FakeModels(script, plain)
        self.aio = SimpleNamespace(models=self.models)
