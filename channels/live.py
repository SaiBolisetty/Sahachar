"""Live voice: one spoken conversation between an owner and the assistant, on Gemini's native audio.

The model hears the owner and speaks back in real time, and it can be interrupted. Everything
else is what a typed turn already does, kept exactly:

  what was heard      -> turn_begin, with the words, marked as heard by voice
  the model's calls   -> the same business tools, over the same connection, bound to that turn
  what was said       -> turn_end, with the transcript of the reply

So a spoken amount is read back before it is saved, a helper keeps only their powers, and the
books are written by the core, never by the model. What a helper may not do alone is not
refused: it is planned, nothing is saved, and it waits on the owner's phone for their yes.

One thing a typed turn can do that this cannot: hold a sentence back until its amounts are
checked. Speech goes out as it is made. Here the check runs on the transcript of what was said,
and a figure that is in no record is flagged to the owner and kept in the log.

Off unless LIVE_VOICE is on. Nothing here is imported by the rest of the app when it is off.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from .agent import BUDGET_MESSAGES, SYSTEM, for_model, numbers_in, split_amounts, tidy

logger = logging.getLogger("channels")

# Added to the assistant's standing instructions for a spoken conversation. Short on purpose:
# the instructions above it already say what to do, this only says how to do it aloud.
LIVE = """

YOU ARE SPEAKING ALOUD, IN REAL TIME
This conversation is by voice both ways. Everything above still holds. In addition:
- Speak the way the owner speaks, in their language and their mix of languages. Short sentences.
  Nothing that only works written down: no lists, no symbols, no ids.
- Say an amount the way people say it, and only an amount that a tool result or the owner gave
  you. Never work out a sum yourself. The tools do that.
- The owner may stop you or correct themselves halfway ("oka kilo... kaadu, ara kilo"). What they
  said last is what they mean.
- When you did not catch a name or a number, or there is noise, ask one short question. Never guess.
- A tool result with status "needs_confirmation" means nothing was saved. Ask its question aloud,
  with the name and the amount, and stop. When the owner answers, call confirm with that
  proposal_id: yes, no, or edit with the corrected fields.
- A tool result with status "waiting_for_owner" means the person speaking may not do this alone, and
  it has been sent to the owner's phone for their yes. Nothing was saved. Say exactly that, and stop.
- A tool result with status "not_allowed" means the person speaking may not do this at all. Say that
  the owner has to do it, and stop.
- After something is saved, say what was saved in one short sentence. Then think one step ahead, as
  above: if it changes something else the owner should know (this customer already owes money, stock
  will run short, a reminder moved, two orders fall on the same day), say that in one more short
  sentence and offer the next step. One thing, never a list. If nothing follows from it, stop.
- A line that begins with "[screen]" is not the owner speaking. It tells you what they tapped.
"""

# Tried and dropped (2026-11-26): telling the model to say "Sare" before a tool call. The first word
# came at 1.1 s instead of 2.1 s, but the answer itself came 0.7 s later, and one time in three the
# model ended its turn after the word, which split one exchange into two turns.

UNHEARD = "[spoken, and the words could not be made out]"
NO_REPLY_AFTER = 4.0        # seconds a result may go unspoken before the owner's next words start a new turn
USAGE_GRACE = 0.3           # seconds a finished turn stays open for the token count that follows the last word


class LiveProblem(RuntimeError):
    """A live session that cannot start or cannot go on. `code` is for the page, the text for the owner."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class LiveSettings:
    enabled: bool
    model: str
    location: str | None        # where the live model is served, when not where the other models are
    voice: str | None
    usd_in_per_mtok: float      # 0 when the price has not been set: then no cost is claimed
    usd_out_per_mtok: float
    tools: tuple[str, ...] = ()     # only these tools are offered by voice; empty offers them all

    @classmethod
    def load(cls, env: dict[str, str] | None = None) -> "LiveSettings":
        if env is None:
            from mcp_server.config import _merged_env

            env = _merged_env()
        return cls(
            enabled=(env.get("LIVE_VOICE") or "").strip().lower() in ("1", "true", "yes", "on"),
            model=(env.get("LIVE_MODEL") or "gemini-3.8-live").strip(),
            location=(env.get("LIVE_LOCATION") or "").strip() or None,
            voice=(env.get("LIVE_VOICE_NAME") or "").strip() or None,
            usd_in_per_mtok=float(env.get("LIVE_PRICE_IN_USD_PER_MTOK") or 0),
            usd_out_per_mtok=float(env.get("LIVE_PRICE_OUT_USD_PER_MTOK") or 0),
            tools=tuple(t.strip() for t in (env.get("LIVE_TOOLS") or "").split(",") if t.strip()),
        )


class ModelSession(Protocol):
    """The live model, as the session needs it. Gemini is one of these; the tests have another."""

    async def send_audio(self, pcm: bytes) -> None: ...
    async def send_text(self, text: str) -> None: ...
    async def send_tool_results(self, results: list[dict[str, Any]]) -> None: ...
    def events(self) -> AsyncIterator[dict[str, Any]]: ...


Send = Callable[[Any], Awaitable[None]]     # a dict is an event for the page; bytes are audio to play


class LiveSession:
    """One owner, one conversation. Feed it what the model sends; it keeps the books straight."""

    def __init__(self, *, brain: Any, seller_id: str, send: Send, live: LiveSettings,
                 lock: asyncio.Lock | None = None, usd_inr: float = 0.0,
                 allow: Callable[[str], bool] | None = None, helper: dict[str, Any] | None = None,
                 notify: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None) -> None:
        """`helper` is who is speaking when it is not the owner. `notify(seller_id, {"text": ...})`
        reaches the owner's own phone, for what a helper asked that needs the owner's yes."""
        self.brain, self.seller_id, self.send, self.live = brain, seller_id, send, live
        self.helper, self.notify = helper, notify
        self.lock = lock or asyncio.Lock()
        self.usd_inr = usd_inr
        self.allow = allow or (lambda name: True)
        # Spoken turns join the owner's one conversation, so the app shows them and the next
        # typed message knows about them. The channel still says how they arrived.
        self.bind = {"seller_id": seller_id, "channel": "live", "thread_key": f"web:{seller_id}"}
        self.language = "te"
        self.model: ModelSession | None = None
        self._base_known: set[str] = set()
        self._calls: asyncio.Future | None = None
        self._closing: asyncio.Future | None = None     # a finished turn, about to be put on record
        self._hurry = asyncio.Event()
        self._cancelled: set[str] = set()
        self.turns = 0
        # Set when this month's budget runs out partway through a conversation: the socket then ends it.
        self.over_budget = asyncio.Event()
        self._reset()

    def _reset(self, carry: str = "") -> None:
        self.heard = carry                  # the owner's words in this turn, as transcribed
        self.heard_at: float | None = None  # when the last of them arrived
        self.said = ""
        self.turn_id: str | None = None
        self.logged = ""                    # the words turn_begin was given
        self.steps: list[dict[str, Any]] = []
        self.known: set[str] = set()
        self.first_audio_ms: int | None = None
        self.interrupted = False
        self.started: float | None = None
        self.usage = {"tokens_in": 0, "tokens_out": 0}
        self.answered_at: float | None = None   # when the tools' results last went back to the model
        self.spoke_since = False                # whether it has spoken since then
        # Where a reply's time went, in milliseconds: until the model called a tool, opening the
        # turn, and from the tools' results going back until the model spoke about them.
        self.marks: dict[str, int] = {}

    # -- opening ---------------------------------------------------------------------------

    async def open(self) -> dict[str, Any]:
        """What the model is connected with: its instructions, the tools, the owner's words to listen for."""
        began = await self.brain.call("live_begin", {}, **self.bind)
        if began.get("status") != "ok":
            raise LiveProblem("unavailable", "; ".join(began.get("problems") or ["Live voice could not start."]))
        self.language = (began.get("language") or "te")[:2]
        if began["budget"]["exceeded"]:
            raise LiveProblem("budget", BUDGET_MESSAGES.get(self.language, BUDGET_MESSAGES["en"]))
        self._base_known = numbers_in(began["context"])
        tools = [t for t in await self.brain.tools(("business",)) if self.allow(t.name)
                 and (not self.live.tools or t.name in self.live.tools)]
        try:
            terms = list((await self.brain.call("speech_terms", {}, **self.bind)).get("terms") or [])
        except Exception:  # noqa: BLE001
            terms = []      # names to listen for are a help, never a condition
        return {
            "instruction": SYSTEM + LIVE
            + "\n\nCONTEXT, as it was when this conversation began\n" + began["context"],
            "tools": [{"name": t.name, "description": t.description, "parameters_json_schema": t.input_schema}
                      for t in tools],
            "language": self.language, "terms": terms[:50], "business": began.get("business"),
        }

    # -- the conversation ------------------------------------------------------------------

    async def run(self, model: ModelSession) -> None:
        """Handle what the model sends, until it stops."""
        self.model = model
        try:
            async for event in model.events():
                await self.handle(event)
        finally:
            await self._finish_calls()
            await self._close_now()
            await self.close_turn(final=True)

    async def _close_after(self, wait: float) -> None:
        try:
            await asyncio.wait_for(self._hurry.wait(), wait)
        except asyncio.TimeoutError:
            pass
        await self.close_turn()

    async def _close_now(self) -> None:
        """Whatever turn is waiting to be closed is closed before anything else is taken in."""
        closing, self._closing = self._closing, None
        if closing is not None:
            self._hurry.set()
            await asyncio.gather(closing, return_exceptions=True)

    async def handle(self, event: dict[str, Any]) -> None:
        kind, now = event["type"], time.perf_counter()
        if self._closing is not None and kind != "usage":
            await self._close_now()         # the next thing has begun: the last turn is over
        if kind == "heard":
            if event.get("text"):
                if self._owed_a_reply() and now - (self.answered_at or now) > NO_REPLY_AFTER:
                    await self.close_turn()     # the model never spoke about what it did; the owner has moved on
                if self.started is None:
                    self.started = now
                self.heard += event["text"]
                self.heard_at = now
                await self.send({"type": "heard", "text": self.heard.strip()})
        elif kind == "speech_end":
            self.heard_at = now
        elif kind == "audio":
            if self.answered_at is not None and not self.spoke_since:
                self.marks.setdefault("reply_ms", int((now - self.answered_at) * 1000))
                if self.heard_at is not None:
                    self.marks.setdefault("answer_ms", max(0, int((now - self.heard_at) * 1000)))
            self.spoke_since = True
            if self.first_audio_ms is None and self.heard_at is not None:
                self.first_audio_ms = max(0, int((now - self.heard_at) * 1000))
                await self.send({"type": "speaking", "ms": self.first_audio_ms})
            await self.send(event["data"])
        elif kind == "said":
            if event.get("text"):
                self.spoke_since = True
                self.said += event["text"]
                await self.send({"type": "said", "text": self.said.strip()})
        elif kind == "tool_calls":
            # Run beside this loop: the words that go with a call can arrive a moment after it.
            if self.heard_at is not None:
                self.marks.setdefault("to_call_ms", max(0, int((now - self.heard_at) * 1000)))
            earlier = self._calls
            self._calls = asyncio.ensure_future(self._run_calls(event["calls"], earlier))
        elif kind == "cancelled":
            self._cancelled.update(event.get("ids") or [])
        elif kind == "interrupted":
            self.interrupted = True
            await self.send({"type": "interrupted"})
        elif kind == "usage":
            self.usage = {"tokens_in": max(self.usage["tokens_in"], int(event.get("tokens_in") or 0)),
                          "tokens_out": max(self.usage["tokens_out"], int(event.get("tokens_out") or 0))}
        elif kind == "turn_complete":
            await self._finish_calls()
            # The model ends its turn when it calls a tool, and speaks about the result in a turn
            # that follows. Both are one exchange with the owner, so the first ending is not the end.
            if not self._owed_a_reply():
                # Not at once: the count of what the reply used arrives just behind its last word.
                self._hurry = asyncio.Event()
                self._closing = asyncio.ensure_future(self._close_after(USAGE_GRACE))
        elif kind == "going_away":
            await self.send({"type": "ending", "seconds": event.get("seconds")})

    def _owed_a_reply(self) -> bool:
        """True between the tools' results going back and the model saying something about them."""
        return self.turn_id is not None and self.answered_at is not None and not self.spoke_since

    def heard_to_voice(self, ms: Any) -> None:
        """What the owner's own device measured: from when they stopped speaking to when they heard
        the first word of the reply. With real speech this is the response time: the transcript of
        what was said arrives late, about when the reply starts, so the server cannot time it."""
        try:
            self.marks.setdefault("voice_ms", max(0, min(int(ms), 60_000)))
        except (TypeError, ValueError):
            pass

    async def tapped(self, text: str) -> None:
        """The owner answered on the screen, not aloud. The model is told, so it does not ask again."""
        if self.model is not None:
            await self.model.send_text(f"[screen] {text[:300]}")

    # -- one turn --------------------------------------------------------------------------

    async def _settle(self, quiet: float = 0.2, at_most: float = 1.2) -> None:
        """Wait for the transcript of what was just said. It is sent beside the audio, not ahead of it."""
        began = time.perf_counter()
        while time.perf_counter() - began < at_most:
            if self.heard.strip() and self.heard_at is not None and time.perf_counter() - self.heard_at >= quiet:
                return
            await asyncio.sleep(0.05)

    async def _begin(self) -> str:
        if self.turn_id is None:
            self.logged = self.heard.strip()
            text = self.logged or UNHEARD
            opening = time.perf_counter()
            begin = await self.brain.call("turn_begin", {"text": text, "stt": {
                "provider": "gemini-live", "model": self.live.model, "text": self.logged, "seconds": 0,
                "language": self.language}}, **self.bind)
            if begin.get("status") != "ok":
                raise LiveProblem("unavailable", f"turn_begin failed: {begin.get('problems') or begin}")
            self.turn_id = begin["turn_id"]
            self.marks["begin_ms"] = int((time.perf_counter() - opening) * 1000)
            self.known = numbers_in(begin["context"]) | numbers_in(text)
            if self.started is None:
                self.started = time.perf_counter()
        return self.turn_id

    async def _run_calls(self, calls: list[dict[str, Any]], earlier: asyncio.Future | None) -> None:
        if earlier is not None:
            await asyncio.gather(earlier, return_exceptions=True)
        await self._settle()
        answers: list[dict[str, Any]] = []
        async with self.lock:
            try:
                turn_id = await self._begin()
            except Exception as e:  # noqa: BLE001
                logger.exception("a live turn could not be opened")
                turn_id, problem = None, {"status": "error", "problems": [f"{type(e).__name__}: {str(e)[:160]}"]}
            for call in calls:
                name, args, t0 = call["name"], dict(call.get("args") or {}), time.perf_counter()
                await self.send({"type": "working", "tool": name})
                if turn_id is None:
                    result = problem
                elif not self.allow(name):
                    result = {"status": "invalid", "problems": [f"There is no tool called {name}."]}
                else:
                    try:
                        result = await self.brain.call(name, args, turn_id=turn_id, **self.bind)
                        if result.get("status") == "not_allowed" and self.helper is not None:
                            result = await self._ask_owner(name, args, turn_id, result)
                    except Exception as e:  # noqa: BLE001
                        detail = getattr(e, "detail", None) or f"{type(e).__name__}: {str(e)[:160]}"
                        result = {"status": "error", "problems": [str(detail)]}
                step = {"tool": name, "args": args, "status": result.get("status"),
                        "summary": result.get("summary") or result.get("question") or result.get("says")
                        or "; ".join(result.get("problems") or []) or None,
                        "result": result, "ms": int((time.perf_counter() - t0) * 1000)}
                self.steps.append(step)
                shown = {"type": "step", **{k: step[k] for k in ("tool", "status", "summary", "ms")}}
                if step["status"] == "needs_confirmation":
                    shown["ask"] = {k: result.get(k) for k in ("proposal_id", "question", "readback", "why_codes")}
                await self.send(shown)
                answers.append({"id": call.get("id"), "name": name, "response": for_model(result)})
        answers = [a for a in answers if a["id"] not in self._cancelled]
        if answers and self.model is not None:
            await self.model.send_tool_results(answers)
            self.answered_at, self.spoke_since = time.perf_counter(), False

    async def _ask_owner(self, name: str, args: dict[str, Any], turn_id: str, refused: dict[str, Any]) -> dict[str, Any]:
        """A helper asked for something beyond their powers. Rather than a flat no, the core plans
        it, saves nothing, and leaves it as a question only the owner can answer."""
        who = (self.helper or {}).get("name") or "A helper"
        held = await self.brain.call("hold_for_owner", {"tool": name, "args": args, "asked_by": who},
                                     turn_id=turn_id, **self.bind)
        if held.get("status") == "not_allowed":
            return refused
        if held.get("status") == "waiting_for_owner" and self.notify is not None:
            try:
                await self.notify(self.seller_id, {"title": f"{who} needs your yes", "text": held["question"]})
            except Exception:  # noqa: BLE001
                logger.exception("the owner could not be told that a helper is waiting")
        return held

    async def _finish_calls(self) -> None:
        calls, self._calls = self._calls, None
        if calls is not None:
            await asyncio.gather(calls, return_exceptions=True)

    async def close_turn(self, final: bool = False) -> None:
        """The model has finished speaking (or was stopped). Put the turn on record and tell the page."""
        heard, said = self.heard.strip(), tidy(self.said)
        if self.turn_id is None:
            if self.interrupted and not final and heard:
                # Stopped before anything was done: what they said runs on into what they say next.
                self.said, self.interrupted, self.first_audio_ms = "", False, None
                return
            if not heard:
                self._reset()       # the model spoke unasked, or there was only noise: not a turn
                return
            async with self.lock:
                try:
                    await self._begin()
                except Exception:  # noqa: BLE001
                    logger.exception("a live turn could not be recorded")
                    self._reset()
                    return
        # The amount check, on what was actually said. The records are already right; this is
        # about the sentence. A rupee figure spoken as fact must be in a record, a tool result or
        # the owner's own words.
        results = json.dumps([for_model(s["result"]) for s in self.steps], ensure_ascii=False, default=str)
        firm, estimates = split_amounts(said)
        invented = sorted(firm - (self._base_known | self.known | numbers_in(heard) | numbers_in(results)))
        guard: dict[str, Any] = {}
        if invented:
            guard = {"invented_amounts": invented, "outcome": "flagged_after_speaking"}
            logger.warning("live voice said an amount that is in no record: %s", invented)
        ms = int((time.perf_counter() - self.started) * 1000) if self.started is not None else 0
        tools_ms = sum(s["ms"] for s in self.steps)
        cost_usd = (self.usage["tokens_in"] * self.live.usd_in_per_mtok
                    + self.usage["tokens_out"] * self.live.usd_out_per_mtok) / 1_000_000
        spent = {**self.usage, "priced": bool(self.live.usd_in_per_mtok or self.live.usd_out_per_mtok),
                 "cost_inr": round(cost_usd * self.usd_inr, 4)}
        late = heard[len(self.logged):].strip() if heard.startswith(self.logged) else ""
        reply = said or " ".join(s["summary"] for s in self.steps if s["summary"]) or ""
        try:
            await self.brain.call("turn_end", {
                "turn_id": self.turn_id, "reply": reply, "model": self.live.model, "ms": ms,
                "meta": {"live": True, "interrupted": self.interrupted, "live_usage": spent,
                         "timing": {"first_audio_ms": self.first_audio_ms, "tools_ms": tools_ms, **self.marks},
                         **({"heard_after": late} if late and not self.interrupted else {}),
                         **({"guard": guard} if guard else {})}}, **self.bind)
            if self.usage["tokens_in"] or self.usage["tokens_out"]:
                used = await self.brain.call("live_usage", {**self.usage, "cost_inr": spent["cost_inr"]}, **self.bind)
                if isinstance(used, dict) and (used.get("budget") or {}).get("exceeded"):
                    self.over_budget.set()
        except Exception:  # noqa: BLE001
            logger.exception("a live turn could not be closed")
        self.turns += 1
        await self.send({
            "type": "turn", "turn_id": self.turn_id, "heard": self.logged or heard, "said": said,
            "steps": [{k: s[k] for k in ("tool", "status", "summary", "ms")} for s in self.steps],
            "first_audio_ms": self.first_audio_ms, "tools_ms": tools_ms, "ms": ms, "timing": dict(self.marks),
            "interrupted": self.interrupted, "flag": guard or None, "usage": spent,
        })
        # Words that came in while the reply was being cut off belong to the next turn.
        self._reset(carry=late + " " if late and self.interrupted else "")


# -- Gemini -------------------------------------------------------------------------------


class GeminiLive:
    """Gemini's live session, as a ModelSession: its messages turned into the few events above."""

    def __init__(self, session: Any) -> None:
        self._session = session

    async def send_audio(self, pcm: bytes) -> None:
        from google.genai import types

        await self._session.send_realtime_input(audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))

    async def send_text(self, text: str) -> None:
        await self._session.send_realtime_input(text=text)

    async def send_tool_results(self, results: list[dict[str, Any]]) -> None:
        from google.genai import types

        await self._session.send_tool_response(function_responses=[
            types.FunctionResponse(id=r["id"], name=r["name"], response=r["response"]) for r in results])

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            got = False
            async for message in self._session.receive():       # one model turn at a time
                got = True
                for event in read_message(message):
                    yield event
            if not got:
                return      # the connection has closed


def read_message(message: Any) -> list[dict[str, Any]]:
    """One message from the live model, as events. Kept apart from the connection so it can be tested."""
    out: list[dict[str, Any]] = []
    content = getattr(message, "server_content", None)
    if content is not None:
        if content.input_transcription is not None and content.input_transcription.text:
            out.append({"type": "heard", "text": content.input_transcription.text})
        if content.interrupted:
            out.append({"type": "interrupted"})
        for part in (content.model_turn.parts or []) if content.model_turn else []:
            data = getattr(part.inline_data, "data", None) if part.inline_data is not None else None
            if data:
                out.append({"type": "audio", "data": data})
        if content.output_transcription is not None and content.output_transcription.text:
            out.append({"type": "said", "text": content.output_transcription.text})
        if content.turn_complete:
            out.append({"type": "turn_complete"})
    activity = getattr(message, "voice_activity", None)
    if activity is not None and "END" in str(getattr(activity, "voice_activity_type", "") or "").upper():
        out.append({"type": "speech_end"})
    call = getattr(message, "tool_call", None)
    if call is not None and call.function_calls:
        out.append({"type": "tool_calls", "calls": [
            {"id": c.id, "name": c.name, "args": dict(c.args or {})} for c in call.function_calls]})
    cancelled = getattr(message, "tool_call_cancellation", None)
    if cancelled is not None and cancelled.ids:
        out.append({"type": "cancelled", "ids": list(cancelled.ids)})
    usage = getattr(message, "usage_metadata", None)
    if usage is not None:
        out.append({"type": "usage", "tokens_in": usage.prompt_token_count or 0,
                    "tokens_out": (usage.response_token_count or 0) + (usage.thoughts_token_count or 0)})
    going = getattr(message, "go_away", None)
    if going is not None:
        out.append({"type": "going_away", "seconds": str(getattr(going, "time_left", "") or "")})
    return out


def gemini_config(opened: dict[str, Any], live: LiveSettings) -> Any:
    """How a live session is set up: speech out, transcripts of both sides, the owner free to interrupt."""
    from google.genai import types

    hints = {"te": ["te-IN", "en-IN"], "hi": ["hi-IN", "en-IN"], "ta": ["ta-IN", "en-IN"], "mr": ["mr-IN", "en-IN"],
             "en": ["en-IN"]}.get(opened["language"], ["en-IN"])
    heard = types.AudioTranscriptionConfig(language_codes=hints)    # hints only: mixed speech is still followed
    speech = None
    if live.voice:
        speech = types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=live.voice)))
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=opened["instruction"],
        tools=[types.Tool(function_declarations=[types.FunctionDeclaration(**t) for t in opened["tools"]])],
        input_audio_transcription=heard,
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS),
        speech_config=speech,
    )


@asynccontextmanager
async def gemini_connect(client: Any, opened: dict[str, Any], live: LiveSettings) -> AsyncIterator[ModelSession]:
    async with client.aio.live.connect(model=live.model, config=gemini_config(opened, live)) as session:
        yield GeminiLive(session)
