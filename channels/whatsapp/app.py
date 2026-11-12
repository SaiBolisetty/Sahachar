"""The WhatsApp channel: the owner talks to the assistant from their own WhatsApp.

It is one more MCP client of the core, exactly like the web console. A message from Meta is
checked for Meta's signature, matched to a business by the sender's number, and run through
the same assistant. Only a registered owner's own number is ever answered.

  GET  /webhook    Meta's one-time verification handshake
  POST /webhook    incoming messages: text, voice notes, photos, button taps

This app has no other routes, so it is the only part that needs a public HTTPS address.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response

from mcp_server.config import Settings, get_settings
from mcp_server.state import make_chat_client

from ..agent import Agent
from ..brain_client import Brain
from ..public import add_public_pages
from ..speech import Speech
from .client import WhatsApp

logger = logging.getLogger("channels")

HEARD_NOTHING = {
    "te": "Emi vinipinchaledu. Inkosari voice note pampandi.",
    "hi": "Kuch sunai nahi diya. Ek baar phir voice note bhejiye.",
    "en": "I couldn't hear anything in that. Please send the voice note again.",
}
CANNOT_READ = {
    "te": "Idi naaku chadavadam raadu. Text, voice note leda photo pampandi.",
    "hi": "Yeh main padh nahi sakta. Text, voice note ya photo bhejiye.",
    "en": "I can't read that kind of message. Send text, a voice note or a photo.",
}
TROUBLE = {
    "te": "Edo samasya vachindi, mee message process kaledu. Konchem sepu tarvata malli pampandi.",
    "hi": "Kuch gadbad ho gayi, aapka message process nahi hua. Thodi der baad phir bhejiye.",
    "en": "Something went wrong and your message was not processed. Please send it again in a little while.",
}
MAX_PER_MINUTE = 20   # messages from one number; a stuck phone or a script cannot run up the bill


def said(table: dict[str, str], language: str) -> str:
    return table.get(language[:2], table["en"])


class WhatsAppChannel:
    def __init__(self, settings: Settings | None = None, *, brain: Brain | None = None,
                 genai_client: Any | None = None, speech: Any | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings or get_settings()
        self._given = (brain, genai_client, speech)
        self.client = WhatsApp(self.settings, transport)
        self.brain: Brain | None = None
        self.agent: Agent | None = None
        self.speech: Any = None
        self._owns_brain = False
        self._tasks: set[asyncio.Future] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._handled: OrderedDict[str, None] = OrderedDict()   # message ids: Meta delivers more than once
        self._recent: dict[str, deque[float]] = {}
        self._terms: dict[str, tuple[float, list[str]]] = {}   # seller id -> (when fetched, names for the recogniser)

    # ----- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        brain, genai_client, speech = self._given
        self._owns_brain = brain is None
        self.brain = brain or Brain(
            url=self.settings.brain_url or f"http://{self.settings.mcp_host}:{self.settings.mcp_port}/mcp",
            token=self.settings.mcp_service_token)
        if self._owns_brain:
            await self.brain.start()
        try:
            genai_client = genai_client or make_chat_client(self.settings)
        except Exception:  # noqa: BLE001
            logger.exception("the chat model client could not be created")
        self.agent = Agent(self.settings, self.brain, genai_client)
        self.speech = speech or Speech(self.settings)

    async def stop(self) -> None:
        await self.idle(5.0)
        await self.client.close()
        if self.speech is not None and hasattr(self.speech, "close"):
            await self.speech.close()
        if self._owns_brain and self.brain is not None:
            await self.brain.stop()

    def _spawn(self, work: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def idle(self, timeout: float = 30.0) -> None:
        """Wait until every message received so far has been answered."""
        while pending := [t for t in self._tasks if not t.done()]:
            _, waiting = await asyncio.wait(pending, timeout=timeout)
            if waiting:
                return

    # ----- incoming ---------------------------------------------------------

    async def receive(self, payload: dict[str, Any]) -> int:
        """Take a webhook body whose signature has been checked. Returns how many messages
        were accepted; each is answered in the background so Meta gets its 200 at once."""
        accepted = 0
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                if change.get("field") != "messages":
                    continue
                if (value.get("metadata") or {}).get("phone_number_id") != self.settings.whatsapp_phone_number_id:
                    continue        # another number on the same Meta app
                for message in value.get("messages") or []:   # delivery receipts sit in "statuses" and are ignored
                    message_id, sender = message.get("id"), message.get("from")
                    if not message_id or not sender or message_id in self._handled:
                        continue
                    self._handled[message_id] = None
                    while len(self._handled) > 5000:
                        self._handled.popitem(last=False)
                    self._spawn(self._handle(message_id, str(sender), message))
                    accepted += 1
        return accepted

    def _too_many(self, sender: str) -> bool:
        now = time.monotonic()
        recent = self._recent.setdefault(sender, deque())
        while recent and now - recent[0] > 60:
            recent.popleft()
        recent.append(now)
        return len(recent) > MAX_PER_MINUTE

    async def _handle(self, message_id: str, sender: str, message: dict[str, Any]) -> None:
        assert self.brain is not None and self.agent is not None
        try:
            found = await self.brain.call("seller_by_phone", {"phone": sender})
        except Exception:  # noqa: BLE001
            logger.exception("could not look up the sender of a WhatsApp message")
            return
        if found.get("status") != "ok":
            # Owner only. A stranger writing to this number gets no answer and costs nothing.
            logger.info("WhatsApp message from a number that is not a registered owner: ignored")
            return
        seller_id, language = found["seller"]["id"], found["seller"]["primary_language"] or "en"
        if self._too_many(sender):
            logger.warning("WhatsApp: more than %s messages a minute for business %s; dropped one",
                           MAX_PER_MINUTE, seller_id[:8])
            return
        if message.get("type") not in ("reaction", "system", "unsupported"):
            self._spawn(self.client.seen(message_id))     # ticks and "typing" only when an answer follows
        async with self._locks.setdefault(seller_id, asyncio.Lock()):   # one turn at a time per business
            try:
                result = await self._turn(seller_id, language, message)
                if result is not None:
                    await self._answer(sender, result)
            except Exception:  # noqa: BLE001
                logger.exception("a WhatsApp turn failed for business %s", seller_id[:8])
                try:
                    await self.client.send_text(sender, said(TROUBLE, language))
                except Exception:  # noqa: BLE001
                    logger.exception("and the apology could not be sent either")

    async def _speech_terms(self, seller_id: str) -> list[str]:
        """This owner's names for the recogniser, fetched at most every five minutes."""
        cached = self._terms.get(seller_id)
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        try:
            found = list((await self.brain.call("speech_terms", {}, seller_id=seller_id)).get("terms") or [])
        except Exception:
            logger.exception("speech terms could not be fetched")
            found = cached[1] if cached else []
        self._terms[seller_id] = (time.monotonic(), found)
        return found

    async def _turn(self, seller_id: str, language: str, message: dict[str, Any]) -> dict[str, Any] | None:
        kind = message.get("type")
        if kind == "text":
            text = str((message.get("text") or {}).get("body") or "").strip()
            return await self.agent.run_turn(seller_id, text[:4000], channel="whatsapp") if text else None
        if kind == "button":            # a quick-reply button on a template message
            text = str((message.get("button") or {}).get("text") or "").strip()
            return await self.agent.run_turn(seller_id, text[:4000], channel="whatsapp") if text else None
        if kind == "audio":
            data, mime = await self.client.media(str((message.get("audio") or {}).get("id")))
            heard = await self.speech.transcribe(data, "voice.ogg", mime, language, keyterms=await self._speech_terms(seller_id))
            if not heard.get("text"):
                return {"reply": said(HEARD_NOTHING, language)}
            return await self.agent.run_turn(seller_id, heard["text"], channel="whatsapp", stt=heard)
        if kind == "image":
            picture = message.get("image") or {}
            data, mime = await self.client.media(str(picture.get("id")))
            return await self.agent.run_turn(seller_id, str(picture.get("caption") or "").strip()[:2000],
                                             channel="whatsapp", image=(data, mime.split(";")[0].strip()))
        if kind == "interactive":
            return await self._tap(seller_id, message.get("interactive") or {})
        if kind in ("reaction", "system", "unsupported"):
            return None
        return {"reply": said(CANNOT_READ, language)}

    async def _tap(self, seller_id: str, interactive: dict[str, Any]) -> dict[str, Any] | None:
        """A button tap is a turn too: logged and traced, with no model call. The id on the
        button says what it answers; the business it belongs to comes from the sender's number,
        so a made-up id can never reach another business."""
        button = interactive.get("button_reply") or {}
        kind, _, rest = str(button.get("id") or "").partition(":")
        ref, _, choice = rest.rpartition(":")
        if kind == "c" and choice in ("yes", "no"):
            tool, args = "confirm", {"proposal_id": ref, "answer": choice}
        elif kind == "r" and choice in ("done", "snooze"):
            tool, args = "update_commitment", {"commitment": ref, "confidence": 1.0,
                                               **({"status": "done"} if choice == "done" else {"snooze": "tomorrow"})}
        else:
            return None
        bind = {"seller_id": seller_id, "channel": "whatsapp", "thread_key": f"whatsapp:{seller_id}"}
        started = time.perf_counter()
        begin = await self.brain.call("turn_begin", {"text": f"({button.get('title') or choice})"}, **bind)
        result = await self.brain.call(tool, args, turn_id=begin["turn_id"], **bind)
        reply = ("✓ " + (result.get("summary") or "Done.")) if result.get("status") == "done" else \
            "; ".join(result.get("problems") or ["That did not work."])
        await self.brain.call("turn_end", {"turn_id": begin["turn_id"], "reply": reply,
                                           "ms": int((time.perf_counter() - started) * 1000)}, **bind)
        return {"reply": reply}

    # ----- outgoing ---------------------------------------------------------

    async def _answer(self, to: str, result: dict[str, Any]) -> None:
        reply = result.get("reply") or ""
        sources = result.get("sources") or {}
        if reply and sources.get("links"):
            # Where a web answer came from. WhatsApp shows text only, so the sites are named and
            # the search itself is one tap away.
            reply += "\n\n🔎 " + ", ".join(link["title"] for link in sources["links"][:4])
            if sources.get("searched"):
                reply += "\nhttps://www.google.com/search?q=" + quote(sources["searched"][0], safe="")
        questions = result.get("confirmations") or []
        if not questions:
            if reply:
                await self.client.send_text(to, reply)
            # Something to forward goes as a message of its own, so the owner can forward exactly
            # that. When the customer's number is known, a link that opens their chat follows.
            for share in result.get("shares") or []:
                await self.client.send_text(to, share["text"] + (f"\n{share['page']}" if share.get("page") else ""))
                if share.get("phone"):
                    await self.client.send_text(to, f"{share['to']}: {share['link']}")
            return
        # The reply already asks the first question in the owner's language. Yes and no go under
        # it as buttons. A correction is simply typed or spoken as the next message.
        for n, q in enumerate(questions):
            labels = {o["id"]: o["label"] for o in q.get("options") or []}
            await self.client.send_buttons(to, reply if n == 0 else q["question"], [
                {"id": f"c:{q['proposal_id']}:yes", "title": labels.get("yes", "Yes")},
                {"id": f"c:{q['proposal_id']}:no", "title": labels.get("no", "No")}])

    async def push(self, seller_id: str, text: str, buttons: list[dict[str, str]] | None = None) -> dict[str, Any]:
        """Send the owner something they did not just ask for: a reminder, the morning brief.
        WhatsApp allows free text only within 24 hours of the owner's last message. After that
        it has to be an approved template, and an owner who never wrote here is never messaged."""
        if not self.client.ready or self.brain is None:
            return {"sent": False, "reason": "WhatsApp is not configured"}
        reach = await self.brain.call("owner_reach", {}, seller_id=seller_id)
        phone = reach.get("phone")
        if not phone or not reach.get("whatsapp_last_in"):
            return {"sent": False, "reason": "this owner has not used WhatsApp with the assistant"}
        if reach.get("whatsapp_window_open"):
            if buttons:
                await self.client.send_buttons(phone, text, buttons)
            else:
                await self.client.send_text(phone, text)
            return {"sent": True, "as": "message"}
        if self.settings.whatsapp_template:
            await self.client.send_template(phone, text)
            return {"sent": True, "as": "template"}
        return {"sent": False, "reason": "more than 24 hours since the owner wrote, and no template is configured"}

    async def notify(self, seller_id: str, sent: dict[str, Any]) -> dict[str, Any]:
        """What the scheduler hands over: a reminder (with its buttons) or the morning brief."""
        if sent.get("commitment"):
            return await self.push_reminder(seller_id, sent)
        return await self.push(seller_id, sent["text"])

    async def push_reminder(self, seller_id: str, sent: dict[str, Any]) -> dict[str, Any]:
        labels = {b["id"]: b["label"] for b in sent.get("buttons") or []}
        return await self.push(seller_id, sent["text"], [
            {"id": f"r:{sent['commitment']}:done", "title": labels.get("done", "Done")},
            {"id": f"r:{sent['commitment']}:snooze", "title": labels.get("snooze", "Tomorrow")}])

    # ----- the web app Meta talks to ----------------------------------------

    def app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(_: FastAPI):
            await self.start()
            try:
                yield
            finally:
                await self.stop()

        app = FastAPI(title="Sahachar on WhatsApp", lifespan=lifespan, docs_url=None, redoc_url=None,
                      openapi_url=None)

        @app.get("/webhook", response_class=PlainTextResponse)
        async def verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
                         challenge: str = Query("", alias="hub.challenge")) -> str:
            """Meta calls this once, when the webhook address is saved in the app dashboard."""
            if mode != "subscribe" or not self.client.right_verify_token(token):
                raise HTTPException(403, "verification failed")
            return challenge

        @app.post("/webhook")
        async def webhook(request: Request) -> dict[str, Any]:
            body = await request.body()
            if len(body) > 1_000_000:
                raise HTTPException(413, "too large")
            if not self.client.signed_by_meta(body, request.headers.get("x-hub-signature-256")):
                raise HTTPException(403, "bad signature")
            try:
                payload = json.loads(body)
            except ValueError as e:
                raise HTTPException(400, "not JSON") from e
            return {"status": "ok", "accepted": await self.receive(payload if isinstance(payload, dict) else {})}

        add_public_pages(app, self.settings, lambda: self.brain)   # this app is the public one

        @app.get("/health")
        async def health() -> dict[str, Any]:
            return {"status": "ok", "configured": self.client.ready}

        return app


def forward_webhook(app: FastAPI, target: str, client: httpx.AsyncClient | None = None) -> None:
    """On a host that gives one public port, Meta's calls arrive at the owner's app and are passed
    on to the channel listening on the container's own loopback. The body and Meta's signature go
    through untouched, so the channel's own check still decides. `client` is for tests."""
    http = client or httpx.AsyncClient(timeout=25)

    @app.api_route("/webhook", methods=["GET", "POST"], include_in_schema=False)
    async def webhook(request: Request) -> Response:
        body = await request.body()
        if len(body) > 1_000_000:
            raise HTTPException(413, "too large")
        keep = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "x-hub-signature-256")}
        try:
            got = await http.request(request.method, f"{target}/webhook", params=request.query_params.multi_items(),
                                     content=body, headers=keep)
        except httpx.HTTPError as e:
            raise HTTPException(502, "the WhatsApp channel did not answer") from e
        return Response(got.content, status_code=got.status_code, media_type=got.headers.get("content-type"))


def create_app(settings: Settings | None = None) -> FastAPI:
    return WhatsAppChannel(settings).app()
