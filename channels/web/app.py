"""The web channel: a chat page with voice, a memory graph page, and the reminder worker.

Everything here is an MCP client of the core. This process has no database credentials.
It is a local development console: there is no login, so it binds to 127.0.0.1.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from datetime import date, timedelta
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from mcp_server.config import Settings, get_settings
from mcp_server.state import make_chat_client

from ..agent import Agent
from ..brain_client import Brain
from ..public import add_public_pages
from .landing import landing_page
from ..push import Push
from ..speech import Speech, SpeechError
from .admin import install as install_admin
from .interest import install as install_interest
from .owner import SIGNED_IN, Guarded, console_only, install as install_owner, sid

logger = logging.getLogger("channels")
STATIC = Path(__file__).parent / "static"

PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}

HEARD_NOTHING = {
    "te": "Emi vinipinchaledu. Mic daggaraga petti inkosari cheppandi.",
    "hi": "Kuch sunai nahi diya. Mic paas rakhkar phir se boliye.",
    "en": "I couldn't hear anything. Hold the mic closer and try again.",
}


class Services:
    settings: Settings
    brain: Brain
    agent: Agent
    core: Brain       # the core itself; `brain` is the same thing, wrapped in the owner's app
    speech: Speech
    worker: asyncio.Task | None = None
    locks: dict[str, asyncio.Lock]
    languages: dict[str, str]
    terms: dict[str, tuple[float, list[str]]]       # seller id -> (when fetched, names for the recogniser)
    tasks: set[asyncio.Task]
    warmed: float = 0.0


class TurnIn(BaseModel):
    seller_id: str
    text: str = Field(min_length=1, max_length=4000)


class ConfirmIn(BaseModel):
    seller_id: str
    proposal_id: str
    answer: Literal["yes", "no"]
    label: str | None = None


class ReminderIn(BaseModel):
    seller_id: str
    commitment: str
    action: Literal["done", "snooze"]
    label: str | None = None


class HelperIn(BaseModel):
    """The owner inviting someone, changing what they may do, or removing them."""
    seller_id: str = ""
    name: str = Field("", max_length=60)
    phone: str = Field("", max_length=20)
    powers: list[str] = Field(default_factory=lambda: ["orders"])
    helper: str = Field("", max_length=64)
    remove: bool = False


class SellerIn(BaseModel):
    phone: str = Field(min_length=6)
    display_name: str = Field(min_length=1)
    business_name: str = Field(min_length=1)
    language: str = "te"
    interview: bool = True      # a business added by hand is a real new owner: the assistant leads at first


class TtsIn(BaseModel):
    seller_id: str
    text: str = Field(min_length=1, max_length=2400)


class OrderQtyIn(BaseModel):
    item: str = Field(max_length=120)                      # the product's id, from the order's lines
    qty: float = Field(ge=0, le=100_000)                    # 0 takes it off the order


class ActIn(BaseModel):
    """Something the owner did with their own hands in the back office."""
    seller_id: str = ""
    action: Literal["order_status", "order_paid", "payment", "price", "product", "share", "bill", "remind_payment",
                    "stop_sharing", "unpicture", "quick", "answer", "export", "made", "menu_card",
                    "product_edit", "person_edit", "person_add", "reminder_add", "stock_move", "reminder_edit", "money_fix", "order_edit"]
    # Edits: what is changed, by its id from the screen. Only the fields the owner changed are sent.
    ref: str | None = Field(None, max_length=64)
    name: str | None = Field(None, max_length=120)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    forget_aliases: list[str] = Field(default_factory=list, max_length=20)
    active: bool | None = None
    daily_capacity: float | None = Field(None, ge=0, le=1_000_000)
    lead_days: int | None = Field(None, ge=0, le=30)
    hsn: str | None = Field(None, max_length=8)
    gst_rate: float | None = Field(None, ge=0, le=28)
    phone: str | None = Field(None, max_length=20)
    role: Literal["customer", "supplier", "helper", "tenant", "student"] | None = None   # a person added by hand
    repeat: Literal["daily", "weekly", "monthly"] | None = None                         # a reminder added by hand
    qty: float | None = Field(None, gt=0, le=1_000_000)                                  # stock in, out or counted
    stock: Literal["in", "out", "count"] | None = None
    description: str | None = Field(None, max_length=600)                               # a product's, for its page
    remove_images: list[str] = Field(default_factory=list, max_length=6)                # pictures taken off a product
    cover: str | None = Field(None, max_length=64)                                      # the picture shown first
    when: str | None = Field(None, max_length=40)
    remove: bool = False
    quantities: list[OrderQtyIn] = Field(default_factory=list, max_length=40)
    due: str | None = Field(None, max_length=40)
    discount_inr: float | None = Field(None, ge=0, le=10_000_000)
    delivery_inr: float | None = Field(None, ge=0, le=10_000_000)
    order: str | None = Field(None, max_length=40)
    status: str | None = Field(None, max_length=40)
    person: str | None = Field(None, max_length=120)
    amount_inr: float | None = Field(None, gt=0, le=10_000_000)
    direction: Literal["in", "out"] = "in"
    method: str | None = Field(None, max_length=20)
    item: str | None = Field(None, max_length=120)
    unit: str | None = Field(None, max_length=20)
    kind: Literal["price_list", "orders", "dues", "statement", "to_make", "stock"] | None = None
    view: str | None = Field(None, max_length=120)
    head: str | None = Field(None, max_length=30)          # quick money out: what it was for
    note: str | None = Field(None, max_length=200)
    proposal: str | None = Field(None, max_length=64)      # answer: the waiting question
    answer: Literal["yes", "no"] | None = None
    question: str | None = Field(None, max_length=240)
    period: Literal["this_month", "last_month", "three_months"] | None = None    # export
    export: Literal["sales", "money", "gst", "all"] | None = None


# A payment reminder sent from a button has no words of the owner's to go by, so these are fixed.
# What the person owes and how to pay are added underneath from the records.
REMIND = {
    "te": "Namaste {name} garu, mee payment pending undi. Veelainappudu pampagalaru. Dhanyavadalu.",
    "hi": "Namaste {name} ji, aapka payment baaki hai. Jab ho sake bhej dijiye. Dhanyavaad.",
    "en": "Hello {name}, a gentle reminder that your payment is pending. Please send it when you can. Thank you.",
}


class SellerOnly(BaseModel):
    seller_id: str


def create_app(settings: Settings | None = None, brain: Brain | None = None, *,
               genai_client: Any | None = None, run_worker: bool = True,
               notify: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
               mode: Literal["console", "owner"] = "console") -> FastAPI:
    """`notify(seller_id, sent)` is told about every reminder the worker delivers, so another
    channel (WhatsApp) can put it on the owner's phone. `genai_client` and `run_worker` exist
    for tests: a scripted model, and no background worker delivering the development
    database's real reminders from a test process."""
    settings = settings or get_settings()
    svc = Services()
    svc.settings, svc.locks, svc.languages, svc.tasks, svc.terms = settings, {}, {}, set(), {}

    async def tell(seller_id: str, sent: dict[str, Any]) -> None:
        """A reminder or the brief, by every way this owner can be reached when the page is
        closed: WhatsApp and Telegram if those channels are running, and a push to their phone."""
        for name, send in (("chat apps", notify), ("push", push.notify if push.ready else None)):
            if send is None:
                continue
            try:
                logger.info("  %s: %s", name, await send(seller_id, sent))
            except Exception:  # noqa: BLE001
                logger.exception("could not reach the owner by %s", name)

    async def worker() -> None:
        """Deliver due reminders and run periodic upkeep. The scheduler lives with the
        channel because the channel is what knows how to reach the owner."""
        last_upkeep = last_brief = 0.0
        while True:
            try:
                claimed = await svc.brain.call("jobs_claim_due", {"limit": 20})
                for job in claimed.get("jobs", []):
                    sent = await svc.brain.call(
                        "reminder_deliver", {"job_id": job["id"]}, seller_id=job["seller_id"], channel="web",
                        thread_key=f"web:{job['seller_id']}")
                    logger.info("reminder for %s: %s", job["seller_id"][:8], sent.get("text") or sent.get("reason"))
                    if sent.get("sent"):
                        await tell(job["seller_id"], sent)
                for nudge in (await svc.brain.call("nudges_due", {})).get("nudges", []):
                    logger.info("nudge for %s: %s", nudge["seller_id"][:8], nudge["text"][:80])
                    await tell(nudge["seller_id"], nudge)
                if settings.morning_brief and time.monotonic() - last_brief > 60:
                    last_brief = time.monotonic()
                    for seller_id in (await svc.brain.call("brief_due", {})).get("sellers", []):
                        brief = await svc.agent.brief(seller_id)
                        logger.info("morning brief for %s: %s", seller_id[:8],
                                    f"written by {brief['written_by']}" if brief.get("sent") else brief.get("reason"))
                        if brief.get("sent"):
                            await tell(seller_id, {"text": brief["text"]})
                if time.monotonic() - last_upkeep > 300:
                    last_upkeep = time.monotonic()
                    await svc.brain.call("maintenance_tick", {})
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("worker pass failed")
            await asyncio.sleep(15)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        own_brain = brain is None
        svc.core = brain or Brain(
            url=settings.brain_url or f"http://{settings.mcp_host}:{settings.mcp_port}/mcp",
            token=settings.mcp_service_token)
        if own_brain:
            await svc.core.start()
        svc.brain = Guarded(svc.core) if mode == "owner" else svc.core
        client = genai_client
        try:
            client = client or make_chat_client(settings)
        except Exception:  # noqa: BLE001
            logger.exception("the chat model client could not be created")
        svc.agent = Agent(settings, svc.brain, client)
        svc.speech = Speech(settings)
        svc.worker = asyncio.create_task(worker()) if run_worker else None
        try:
            yield
        finally:
            if svc.worker:
                svc.worker.cancel()
            await svc.speech.close()
            await push.close()
            if own_brain:
                await svc.core.stop()

    push = Push(settings, lambda: svc.core)
    app = FastAPI(title="Sahachar", lifespan=lifespan,
                  docs_url="/api/docs" if mode == "console" else None, redoc_url=None,
                  openapi_url="/api/openapi.json" if mode == "console" else None)

    @app.middleware("http")
    async def always_fresh(request: Any, call_next: Any) -> Any:
        """Pages and scripts are revalidated on every load, so an edit shows up at once."""
        response = await call_next(request)
        path = request.url.path
        if not path.startswith(("/api/", "/f/")):      # a stored picture never changes
            response.headers["Cache-Control"] = "no-cache"
        # Search engines may list only the front page. The console, the owner's app and every customer link stay out.
        open_to_search = mode == "owner" and (path in ("/", "/robots.txt", "/sitemap.xml") or path.startswith("/static/"))
        if not open_to_search and "x-robots-tag" not in response.headers:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    async def brain_call(tool: str, args: dict[str, Any] | None = None, **meta: Any) -> dict[str, Any]:
        result = await svc.brain.call(tool, args or {}, **meta)
        if result.get("status") == "error":
            raise HTTPException(502, "; ".join(result.get("problems", ["the core returned an error"])))
        return result

    def lock_for(seller_id: str) -> asyncio.Lock:
        return svc.locks.setdefault(seller_id, asyncio.Lock())

    def bind(seller_id: str) -> dict[str, str]:
        return {"seller_id": seller_id, "channel": "web", "thread_key": f"web:{seller_id}"}

    async def language_of(seller_id: str) -> str:
        if seller_id not in svc.languages:
            listed = await brain_call("sellers_list")
            svc.languages = {s["id"]: s["primary_language"] for s in listed["sellers"]}
        return svc.languages.get(seller_id, "te")

    def spawn(work: Awaitable[Any]) -> asyncio.Task:
        task = asyncio.ensure_future(work)
        svc.tasks.add(task)
        task.add_done_callback(svc.tasks.discard)
        return task

    Emit = Callable[[dict[str, Any]], Awaitable[None]]

    def streamed(run: Callable[[Emit], Awaitable[dict[str, Any]]]) -> StreamingResponse:
        """Run a turn and send what happens while it happens, one JSON object per line. The
        turn finishes even if the page goes away, so nothing the owner said is lost."""
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def work() -> None:
            try:
                await queue.put({"type": "final", "result": await run(queue.put)})
            except HTTPException as e:
                await queue.put({"type": "error", "message": str(e.detail)})
            except Exception as e:  # noqa: BLE001
                logger.exception("a streamed turn failed")
                await queue.put({"type": "error", "message": f"{type(e).__name__}: {e}"})
            await queue.put(None)

        spawn(work())

        async def lines() -> Any:
            while (event := await queue.get()) is not None:
                yield json.dumps(event, ensure_ascii=False, default=str) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def hear(seller_id: str, audio: UploadFile, duration_ms: int, language: str) -> tuple[bytes, str]:
        data = await audio.read()
        if len(data) < 1200:
            raise HTTPException(400, "That recording was too short.")
        if len(data) > 12_000_000:
            raise HTTPException(400, "That recording is too long. Keep it under 30 seconds.")
        return data, await language_of(seller_id)

    async def terms_for(seller_id: str) -> list[str]:
        """This owner's names for the recogniser, fetched at most every five minutes."""
        cached = svc.terms.get(seller_id)
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        try:
            found = list((await brain_call("speech_terms", seller_id=seller_id)).get("terms") or [])
        except Exception:                                    # a recording is never lost over hints
            logger.exception("speech terms could not be fetched")
            found = cached[1] if cached else []
        svc.terms[seller_id] = (time.monotonic(), found)
        return found

    async def transcribe(data: bytes, audio: UploadFile, duration_ms: int, language: str,
                         seller_id: str | None = None) -> dict[str, Any]:
        try:
            return await svc.speech.transcribe(
                data, audio.filename or "audio.webm", audio.content_type or "audio/webm", language,
                seconds=duration_ms / 1000 if duration_ms else None,
                keyterms=await terms_for(seller_id) if seller_id else None)
        except SpeechError as e:
            raise HTTPException(502, str(e)) from e

    def heard_nothing(heard: dict[str, Any], language: str) -> dict[str, Any]:
        return {"reply": HEARD_NOTHING.get(language[:2], HEARD_NOTHING["en"]), "heard": heard,
                "text": "", "steps": [], "confirmations": [], "turn_id": None}

    # ----- pages -----------------------------------------------------------

    def page(name: str) -> Response:
        """A page of the console. In the owner's app the same page is marked before any script
        or style runs, so the operator's controls are never drawn, not even for a moment."""
        if mode == "console":
            return FileResponse(STATIC / name)
        html = (STATIC / name).read_text(encoding="utf-8").replace('<html lang="en">', '<html lang="en" class="owner-app">', 1)
        return Response(html, media_type="text/html; charset=utf-8")

    @app.get("/", include_in_schema=False)
    async def chat_page() -> Response:
        return page("chat.html")

    @app.get("/site", include_in_schema=False)
    async def front_page(lang: str = Query("")) -> Any:
        """The public front page, here for a look from either app; the owner's app also shows it at / to visitors.
        Never listed in search from here: only the real domain's / is."""
        return landing_page(None, lang or None)

    @app.get("/businesses", include_in_schema=False)
    async def businesses_page() -> Response:
        console_only()      # every business at once: the operator's, never an owner's
        if mode != "console":
            raise HTTPException(404, "Not here.")
        return page("businesses.html")

    @app.get("/api/businesses")
    async def businesses() -> dict[str, Any]:
        console_only()
        if mode != "console":
            raise HTTPException(404, "Not here.")
        return await brain_call("sellers_overview", {})

    @app.get("/api/learned-words")
    async def learned(seller_id: str = Query(...)) -> dict[str, Any]:
        console_only()
        if mode != "console":
            raise HTTPException(404, "Not here.")
        return await brain_call("learned_words", {"seller_id": seller_id})

    @app.get("/graph", include_in_schema=False)
    async def graph_page() -> Response:
        console_only()      # the memory graph is a tool for whoever runs the service
        return page("graph.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    # Bill and payment pages. A customer is not signed in: the signed link is the permission,
    # so these reach the core directly, not through the owner's guard.
    add_public_pages(app, settings, lambda: svc.core, notify=tell)

    # ----- setup -----------------------------------------------------------

    @app.get("/api/config")
    async def config() -> dict[str, Any]:
        return {
            "vertex": svc.agent.ready, "sarvam": svc.speech.ready, "model": settings.gemini_model,
            "provider": settings.ai_provider,
            "embedding_model": settings.embedding_model, "stt_model": settings.stt_model,
            "tts_model": settings.tts_model, "budget_inr": settings.budget_inr, "mode": mode,
            "live": bool(getattr(app.state, "live", False)),
            "mcp_url": f"http://{settings.mcp_host}:{settings.mcp_port}/mcp" if mode == "console" else None,
        }

    @app.get("/api/sellers")
    async def sellers(request: Request) -> dict[str, Any]:
        if mode == "owner":     # an owner sees one business: their own
            return {"status": "ok", "sellers": [request.state.seller]}
        listed = await brain_call("sellers_list")
        svc.languages = {s["id"]: s["primary_language"] for s in listed["sellers"]}
        return listed

    @app.post("/api/sellers")
    async def seller_create(body: SellerIn) -> dict[str, Any]:
        console_only()
        created = await brain_call("seller_create", body.model_dump())
        if created.get("status") != "done":
            raise HTTPException(400, "; ".join(created.get("problems", ["could not create the business"])))
        svc.languages[created["seller_id"]] = body.language
        return created

    @app.post("/api/invite")
    async def invite(body: SellerOnly) -> dict[str, Any]:
        """A one-time link for this business's owner to set their PIN in their own app."""
        console_only()
        return await brain_call("owner_invite", {"seller_id": body.seller_id})

    @app.post("/api/token")
    async def token(body: SellerOnly) -> dict[str, Any]:
        console_only()
        return await brain_call("token_issue", {"seller_id": sid(body.seller_id), "label": "issued from the console"})

    # ----- conversation ----------------------------------------------------

    @app.post("/api/warm")
    async def warm() -> dict[str, Any]:
        """The owner has started typing or opened the mic: get the connections ready."""
        if time.monotonic() - svc.warmed > 20:
            svc.warmed = time.monotonic()
            spawn(svc.agent.warm())
        return {"status": "ok"}

    @app.post("/api/turn")
    async def turn(body: TurnIn) -> dict[str, Any]:
        async with lock_for(sid(body.seller_id)):
            return await svc.agent.run_turn(sid(body.seller_id), body.text.strip(), channel="web")

    @app.post("/api/turn/stream")
    async def turn_stream(body: TurnIn) -> StreamingResponse:
        async def run(emit: Emit) -> dict[str, Any]:
            async with lock_for(sid(body.seller_id)):
                return await svc.agent.run_turn(sid(body.seller_id), body.text.strip(), channel="web", on_event=emit)
        return streamed(run)

    @app.post("/api/photo/stream")
    async def photo_stream(seller_id: str = Form(...), image: UploadFile = File(...),
                           text: str = Form("")) -> StreamingResponse:
        """A photo of a bill, an order list, a payment or a product, with an optional line about it.
        The photo is read and then dropped: only what was read is kept, with the turn."""
        seller_id = sid(seller_id)
        kind = (image.content_type or "").split(";")[0].strip().lower()
        if kind not in PHOTO_TYPES:
            raise HTTPException(400, "Send a photo: JPEG, PNG or WebP.")
        data = await image.read()
        if len(data) < 200:
            raise HTTPException(400, "That photo is empty.")
        if len(data) > 8_000_000:
            raise HTTPException(400, "That photo is too large. Keep it under 8 MB.")

        async def run(emit: Emit) -> dict[str, Any]:
            async with lock_for(seller_id):
                return await svc.agent.run_turn(seller_id, text.strip()[:2000], channel="web", image=(data, kind),
                                                on_event=emit)
        return streamed(run)

    @app.post("/api/voice/stream")
    async def voice_stream(
        seller_id: str = Form(...), audio: UploadFile = File(...), duration_ms: int = Form(0),
        language: str = Form(""),
    ) -> StreamingResponse:
        seller_id = sid(seller_id)
        data, seller_language = await hear(seller_id, audio, duration_ms, language)

        async def run(emit: Emit) -> dict[str, Any]:
            heard = await transcribe(data, audio, duration_ms, language or seller_language, seller_id)
            if not heard["text"]:
                return heard_nothing(heard, seller_language)
            await emit({"type": "heard", "text": heard["text"], "heard": heard})
            async with lock_for(seller_id):
                return await svc.agent.run_turn(seller_id, heard["text"], channel="web", stt=heard, on_event=emit)
        return streamed(run)

    @app.post("/api/voice")
    async def voice(
        seller_id: str = Form(...), audio: UploadFile = File(...), duration_ms: int = Form(0),
        language: str = Form(""),
    ) -> dict[str, Any]:
        seller_id = sid(seller_id)
        data, seller_language = await hear(seller_id, audio, duration_ms, language)
        heard = await transcribe(data, audio, duration_ms, language or seller_language, seller_id)
        if not heard["text"]:
            return heard_nothing(heard, seller_language)
        async with lock_for(seller_id):
            return await svc.agent.run_turn(seller_id, heard["text"], channel="web", stt=heard)

    @app.post("/api/tts")
    async def tts(body: TtsIn) -> Response:
        try:
            # "~" marks an estimate on screen. Read aloud it is noise.
            wav = await svc.speech.synthesize(body.text.replace("~", " "), await language_of(sid(body.seller_id)))
        except SpeechError as e:
            raise HTTPException(502, str(e)) from e
        await svc.brain.call("usage_add", {"tts_chars": len(body.text)}, **bind(sid(body.seller_id)))
        return Response(content=wav, media_type="audio/wav")

    async def button_turn(seller_id: str, label: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """A tap is a turn too: it is logged, traced and kept in the conversation buffer,
        with no model call."""
        async with lock_for(seller_id):
            started = time.perf_counter()
            begin = await brain_call("turn_begin", {"text": f"({label})"}, **bind(seller_id))
            result = await svc.brain.call(tool, args, turn_id=begin["turn_id"], **bind(seller_id))
            ok = result.get("status") in ("done", "ok")
            asking = result.get("status") == "needs_confirmation"
            if asking:      # the policy wants the owner's yes first: the same card as in the conversation
                reply = result["question"]
            elif ok:
                reply = "✓ " + (result.get("summary") or result.get("says") or "Done.")
            else:
                reply = "; ".join(result.get("problems", ["That did not work."]))
            await brain_call("turn_end", {"turn_id": begin["turn_id"], "reply": reply,
                                          "ms": int((time.perf_counter() - started) * 1000)}, **bind(seller_id))
            return {"turn_id": begin["turn_id"], "text": f"({label})", "reply": reply, "ok": ok, "result": result,
                    "steps": [{"tool": tool, "args": args, "status": result.get("status"),
                               "summary": result.get("summary")}],
                    "confirmations": [{"proposal_id": result["proposal_id"], "question": result["question"],
                                       "why": result.get("why", []), "options": result.get("options", []),
                                       "tool": tool}] if asking else [],
                    "shares": [result["share"]] if isinstance(result.get("share"), dict) else []}

    @app.get("/api/helpers")
    async def helpers(seller_id: str = Query("")) -> dict[str, Any]:
        return await brain_call("helpers_list", {}, seller_id=sid(seller_id or None))

    @app.post("/api/helpers")
    async def helper_invite_or_change(body: HelperIn) -> dict[str, Any]:
        """The owner invites someone, changes what they may do, or removes them. Never a helper."""
        who = sid(body.seller_id or None)
        allowed = [p for p in body.powers if p in ("orders", "money", "shop")]
        if body.helper:
            args: dict[str, Any] = {"helper": body.helper, "remove": body.remove}
            if not body.remove:
                args["powers"] = allowed
            done = await brain_call("helper_change", args, seller_id=who)
        else:
            done = await brain_call("helper_invite", {"name": body.name, "phone": body.phone, "powers": allowed}, seller_id=who)
        if done.get("status") not in ("done", "ok"):
            raise HTTPException(400 if done.get("status") != "not_allowed" else 403, "; ".join(done.get("problems") or ["That did not work."]))
        return done

    @app.post("/api/confirm")
    async def confirm(body: ConfirmIn) -> dict[str, Any]:
        label = body.label or ("Yes" if body.answer == "yes" else "No")
        return await button_turn(sid(body.seller_id), label, "confirm",
                                 {"proposal_id": body.proposal_id, "answer": body.answer})

    @app.post("/api/reminder")
    async def reminder(body: ReminderIn) -> dict[str, Any]:
        args: dict[str, Any] = {"commitment": body.commitment, "confidence": 1.0}
        if body.action == "done":
            args["status"] = "done"
        else:
            args["snooze"] = "tomorrow"
        return await button_turn(sid(body.seller_id), body.label or body.action, "update_commitment", args)

    @app.get("/api/notifications")
    async def notifications(seller_id: str = Query(...), after: str | None = None) -> dict[str, Any]:
        return await brain_call("notifications_poll", {"after": after}, **bind(sid(seller_id)))

    @app.post("/api/brief")
    async def brief(body: SellerOnly) -> dict[str, Any]:
        """Show what today's morning brief says for this business. A preview: nothing is logged."""
        return await svc.agent.brief(sid(body.seller_id), keep=False)

    @app.get("/api/today")
    async def today(seller_id: str = Query(...)) -> dict[str, Any]:
        return await brain_call("get_today_plan", {}, seller_id=sid(seller_id))

    # ----- back office -----------------------------------------------------
    # Screens read through the same tools the assistant uses, so both always agree. A tap that
    # changes something is a turn like any other: logged, checked by the same policy, and
    # visible in the conversation, so the assistant knows what the owner did here.

    SCREENS: dict[str, tuple[str, dict[str, Any]]] = {
        "today": ("get_today_plan", {}), "dues": ("compute", {"kind": "pending"}),
        "people": ("compute", {"kind": "people"}), "products": ("compute", {"kind": "products"}),
        "reminders": ("compute", {"kind": "reminders"}), "stock": ("compute", {"kind": "stock_on_hand"}),
        "shared": ("compute", {"kind": "shared"}), "money_summary": ("compute", {"kind": "money_summary"}),
        "making": ("making_board", {}), "festival": ("festival_plan", {}), "about": ("shop_knows", {}),
    }

    @app.get("/api/office/{screen}")
    async def office(screen: str, seller_id: str = Query(""), status: str = "open", days: int = Query(30, ge=1, le=366)) -> dict[str, Any]:
        who = sid(seller_id or None)
        if screen == "orders":
            tool, args = "compute", {"kind": "orders", "status": status}
        elif screen == "money":
            tool, args = "compute", {"kind": "payments", "date_from": (date.today() - timedelta(days=days)).isoformat()}
        elif screen in SCREENS:
            tool, args = SCREENS[screen]
        else:
            raise HTTPException(404, "No such screen.")
        return await brain_call(tool, dict(args), seller_id=who)

    @app.post("/api/office/act")
    async def act(body: ActIn) -> dict[str, Any]:
        who, a = sid(body.seller_id or None), body

        def need(*names: str) -> None:
            for name in names:
                if getattr(a, name) in (None, ""):
                    raise HTTPException(422, f"{name} is needed for this.")

        rupees = f"₹{a.amount_inr:g}" if a.amount_inr else ""
        args: dict[str, Any]
        if a.action == "order_status":
            need("order", "status")
            label, tool, args = f"Order {a.order}: {a.status}", "update_order", {"order": a.order, "status": a.status}
        elif a.action == "order_paid":
            need("order", "amount_inr")
            label, tool = f"Received {rupees} for order {a.order}", "record_money"
            args = {"direction": "in", "amount_inr": a.amount_inr, "order": a.order, "method": a.method}
        elif a.action == "payment":
            need("person", "amount_inr")
            label = (f"Received {rupees} from {a.person}" if a.direction == "in" else f"Paid {rupees} to {a.person}")
            tool, args = "record_money", {"direction": a.direction, "amount_inr": a.amount_inr, "counterparty": a.person,
                                          "method": a.method}
        elif a.action == "price":
            need("item", "amount_inr")
            label, tool, args = f"Price of {a.item}: {rupees}", "set_item", {"name": a.item, "price_inr": a.amount_inr}
        elif a.action == "product":
            need("item", "amount_inr")
            label, tool = f"New product {a.item}: {rupees} per {a.unit or 'pc'}", "set_item"
            args = {"name": a.item, "price_inr": a.amount_inr, "unit": a.unit or "pc"}
        elif a.action == "share":
            need("kind")
            label = f"Share: {(a.kind or '').replace('_', ' ')}" + (f" for {a.person}" if a.person else "")
            tool, args = "share_list", {"kind": a.kind, "person": a.person}
        elif a.action == "bill":
            need("order")
            label, tool, args = f"Bill for order {a.order}", "make_bill", {"order": a.order}
        elif a.action == "answer":
            # A waiting question answered with a tap on the Today screen: an order from the shared page, mostly.
            need("proposal", "answer")
            label = ("Yes" if a.answer == "yes" else "No") + (f": {a.question}" if a.question else "")
            tool, args = "confirm", {"proposal_id": a.proposal, "answer": a.answer}
        elif a.action == "export":
            today = date.today()
            first, last = today.replace(day=1), today
            if a.period == "last_month":
                last = first - timedelta(days=1)
                first = last.replace(day=1)
            elif a.period == "three_months":
                first = (first - timedelta(days=62)).replace(day=1)
            label = f"Export {a.export or 'all'}: {first:%d %b} to {last:%d %b}"
            tool, args = "export_books", {"kind": a.export or "all", "date_from": first.isoformat(), "date_to": last.isoformat()}
        elif a.action == "remind_payment":
            need("person")
            words = REMIND.get((await language_of(who))[:2], REMIND["en"]).format(name=a.person)
            label, tool, args = f"Payment reminder for {a.person}", "share_message", {"to": a.person, "text": words, "ask_payment": True}
        elif a.action == "quick":
            # The calculator path: an amount, In or Out, how it was paid or what it was for. One tap,
            # the same ledger as a spoken entry. Money in with no payer is a counter sale.
            need("amount_inr")
            if a.direction == "in":
                label = f"Cash in {rupees}" + (f" from {a.person}" if a.person else "") + (f" by {a.method}" if a.method else "")
                args = {"direction": "in", "amount_inr": a.amount_inr, "counterparty": a.person, "method": a.method,
                        "category": "payment" if a.person else "sale", "note": a.note}
            else:
                label = f"Cash out {rupees}" + (f" to {a.person}" if a.person else "") + (f" for {a.head}" if a.head else "")
                args = {"direction": "out", "amount_inr": a.amount_inr, "counterparty": a.person, "method": a.method,
                        "category": a.head or "other", "note": a.note}
            tool = "record_money"
        elif a.action == "menu_card":
            label, tool, args = "Today's menu card", "menu_card", {}
        elif a.action == "made":
            need("item")
            label, tool, args = f"Made: {a.item}", "mark_made", {"product": a.item}
        elif a.action == "unpicture":
            need("item")
            label, tool, args = f"Picture off {a.item}", "set_item", {"name": a.item, "image": "none"}
        elif a.action == "product_edit":
            # Everything about a product from its Edit form. The name is sent even when unchanged: the tool needs it.
            need("ref", "name")
            label, tool = f"Edit product {a.item or a.name}", "set_item"
            args = {"ref": a.ref, "name": a.name, "price_inr": a.amount_inr, "unit": a.unit, "active": a.active,
                    "aliases": a.aliases, "forget_aliases": a.forget_aliases, "daily_capacity": a.daily_capacity,
                    "lead_days": a.lead_days, "hsn": a.hsn, "gst_rate": a.gst_rate,
                    "description": a.description, "remove_images": a.remove_images, "image": a.cover}
        elif a.action == "person_edit":
            need("ref", "name")
            label, tool = f"Edit {a.person or a.name}", "remember_entity"
            args = {"kind": "person", "ref": a.ref, "name": a.name, "phone": a.phone,
                    "aliases": a.aliases, "forget_aliases": a.forget_aliases}
        elif a.action == "person_add":
            need("name")
            role = a.role or "customer"
            label, tool = f"New {role}: {a.name}", "remember_entity"
            args = {"kind": role, "name": a.name, "phone": a.phone, "aliases": a.aliases}
        elif a.action == "reminder_add":
            need("name", "when")
            label, tool = f"New reminder: {a.name}", "schedule_commitment"
            args = {"kind": "reminder", "title": a.name, "when": a.when, "about": a.person, "repeat": a.repeat}
        elif a.action == "stock_move":
            need("item", "qty", "stock")
            unit = a.unit or "kg"
            label = {"in": "Bought", "out": "Used", "count": "Counted"}[a.stock or "in"] + f" {a.qty:g} {unit} {a.item}"
            tool = "record_stock_move"
            args = {"material": a.item, "qty": a.qty, "unit": unit, "direction": a.stock,
                    "reason": {"in": "purchase", "out": "used", "count": "correction"}[a.stock or "in"],
                    "cost_inr": a.amount_inr if a.stock == "in" else None, "supplier": a.person if a.stock == "in" else None}
        elif a.action == "reminder_edit":
            need("ref")
            if a.status not in (None, "done", "cancelled", "open"):
                raise HTTPException(422, "A reminder is done, cancelled or open.")
            label = ("Cancel reminder" if a.status == "cancelled" else "Done" if a.status == "done" else "Change reminder") \
                + f": {a.item or a.name or ''}".rstrip(": ")
            tool, args = "update_commitment", {"commitment": a.ref, "title": a.name, "when": a.when, "status": a.status}
        elif a.action == "money_fix":
            need("ref")
            if not a.remove:
                need("amount_inr")
            label = f"Remove money entry {a.note or ''}".strip() if a.remove else f"Correct money entry to {rupees}"
            tool, args = "correct_money", ({"entry": a.ref, "remove": True} if a.remove else {"entry": a.ref, "amount_inr": a.amount_inr})
        elif a.action == "order_edit":
            need("order")
            label, tool = f"Edit order {a.order}", "update_order"
            args = {"order": a.order, "set_quantities": [q.model_dump() for q in a.quantities] or None, "due": a.due,
                    "discount_inr": a.discount_inr, "delivery_inr": a.delivery_inr, "notes": a.note}
        else:
            label, tool, args = "Stop sharing" + (f": {a.item or a.view}" if a.item or a.view else ""), "stop_sharing", {"view": a.view}
        if tool not in ("make_bill", "share_message", "confirm", "export_books", "menu_card"):
            args["confidence"] = 1.0        # the owner did this with their own hands
        return await button_turn(who, label, tool, {k: v for k, v in args.items() if v is not None})

    @app.post("/api/office/picture")
    async def product_picture(seller_id: str = Form(""), item: str = Form(...), image: UploadFile = File(...),
                              mode: str = Form(""), ref: str = Form("")) -> dict[str, Any]:
        """A product's picture for the catalogue, from the Products screen. The page shrinks it
        before sending; this keeps it and puts it on the product as a logged turn. By default it is the
        cover (replacing the old one); with mode "add" it joins the product's other pictures, up to six."""
        who = sid(seller_id or None)
        kind = (image.content_type or "").split(";")[0].strip().lower()
        if kind not in ("image/jpeg", "image/png", "image/webp"):
            raise HTTPException(400, "Send a JPG, PNG or WebP picture.")
        data = await image.read()
        if len(data) < 200:
            raise HTTPException(400, "That picture is empty.")
        if len(data) > 1_500_000:
            raise HTTPException(400, "That picture is too large. Keep it under 1.5 MB.")
        kept = await brain_call("file_put", {"kind": "product", "mime": kind, "data_b64": base64.b64encode(data).decode()},
                                seller_id=who)
        if kept.get("status") != "done":
            raise HTTPException(400, " ".join(kept.get("problems") or ["The picture could not be kept."]))
        args: dict[str, Any] = {"name": item.strip(), "confidence": 1.0}
        if ref.strip():
            args["ref"] = ref.strip()
        if mode == "add":
            args["add_images"] = [kept["file_id"]]
            label = f"Another picture for {item.strip()}"
        else:
            args["image"] = kept["file_id"]
            label = f"Picture for {item.strip()}"
        return await button_turn(who, label, "set_item", args)

    # ----- the first minutes with a new owner -------------------------------

    @app.get("/api/onboarding")
    async def onboarding(seller_id: str = Query("")) -> dict[str, Any]:
        return await brain_call("onboarding_state", {}, seller_id=sid(seller_id or None))

    @app.post("/api/onboarding/skip")
    async def onboarding_skip(body: SellerOnly) -> dict[str, Any]:
        return await brain_call("onboarding_skip", {}, seller_id=sid(body.seller_id or None))

    # ----- memory graph ----------------------------------------------------

    @app.get("/api/graph")
    async def graph(seller_id: str = Query(...)) -> dict[str, Any]:
        return await brain_call("inspect_graph", {}, seller_id=sid(seller_id))

    @app.get("/api/node/{node_id}")
    async def node(node_id: str, seller_id: str = Query(...)) -> dict[str, Any]:
        result = await svc.brain.call("inspect_node", {"id": node_id}, seller_id=sid(seller_id))
        if result.get("status") != "ok":
            raise HTTPException(404, "No such node.")
        return result

    @app.get("/api/turns")
    async def turns(seller_id: str = Query(...), limit: int = 40) -> dict[str, Any]:
        return await brain_call("inspect_turns", {"limit": limit}, seller_id=sid(seller_id))

    @app.get("/api/turn/{turn_id}")
    async def turn_detail(turn_id: str, seller_id: str = Query(...)) -> dict[str, Any]:
        result = await svc.brain.call("inspect_turn", {"turn_id": turn_id}, seller_id=sid(seller_id))
        if result.get("status") != "ok":
            raise HTTPException(404, "No such turn.")
        return result

    @app.post("/api/episode")
    async def episode(body: SellerOnly) -> dict[str, Any]:
        console_only()
        return await brain_call("episode_build", {}, **bind(sid(body.seller_id)))

    install_interest(app, brain_call, settings.share_secret or "", mode)   # the front page's form; the console's list
    if mode == "owner":
        install_owner(app, svc, settings, push)
    else:
        install_admin(app, svc, settings)        # the console's own door, once the two secrets are set
    # Live voice (LIVE_VOICE=1): its own page and socket, beside everything above. Off, nothing is added.
    app.state.svc, app.state.lock_for, app.state.push = svc, lock_for, push
    from ..live import LiveSettings

    if LiveSettings.load().enabled:
        from .live_routes import install as install_live

        install_live(app, settings, mode)
        app.state.live = True
    # A made-up business open to anyone (DEMO_MODE=1), so the app can be seen with no keys set.
    from . import demo

    if mode == "owner" and demo.switched_on():
        demo.install(app, svc, settings)
    return app
