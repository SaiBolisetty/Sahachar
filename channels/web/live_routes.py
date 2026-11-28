"""Live voice in the web app: one page and one WebSocket, added only when LIVE_VOICE is on.

The socket carries the owner's microphone up (16 kHz, 16-bit, one channel) and the assistant's
voice down (24 kHz), with small JSON messages beside the audio for what the page shows: the
words heard, the words said, each action as it is taken, and how long each reply took.

A WebSocket does not pass through the app's HTTP middleware, so who is speaking is settled
here, in the same way: the owner's session cookie, their consent, a helper's powers.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse

from mcp_server.config import Settings

from ..agent import BUDGET_MESSAGES
from ..live import LiveProblem, LiveSession, LiveSettings, gemini_connect
from .owner import COOKIE, HELPER, SIGNED_IN

logger = logging.getLogger("channels")
STATIC = Path(__file__).parent / "static"
MAX_CHUNK = 64_000          # bytes of audio in one message: two seconds at 16 kHz
# Why a socket was closed, as the page reads it.
NOT_SIGNED_IN, NO_CONSENT, NOT_HERE, TOO_LONG = 4401, 4428, 4403, 4408


def install(app: FastAPI, settings: Settings, mode: str, *, live: LiveSettings | None = None,
            connect: Callable[[dict[str, Any]], Any] | None = None, max_seconds: float = 600.0) -> None:
    """`connect(opened)` opens the live model; the default is Gemini. Tests pass their own."""
    live = live or LiveSettings.load()
    svc, lock_for = app.state.svc, app.state.lock_for
    holder: dict[str, Any] = {}

    def gemini(opened: dict[str, Any]) -> Any:
        if "client" not in holder:
            from mcp_server.state import make_genai_client

            where = dataclasses.replace(settings, vertex_location=live.location) if live.location else settings
            holder["client"] = make_genai_client(where)
        if holder["client"] is None:
            raise LiveProblem("unavailable", "Live voice needs the Google credentials (VERTEX_CREDENTIALS) to be set.")
        return gemini_connect(holder["client"], opened, live)

    open_model = connect or gemini

    def allow(name: str) -> bool:
        return (name != "look_up" or settings.web_lookup) and (name != "find_nearby" or settings.maps_ready)

    @app.get("/live", include_in_schema=False)
    async def live_page() -> FileResponse:
        return FileResponse(STATIC / "live.html")

    @app.websocket("/api/live")
    async def live_socket(ws: WebSocket) -> None:
        origin = ws.headers.get("origin")
        if origin and urlsplit(origin).netloc != ws.headers.get("host"):
            await ws.close(code=NOT_HERE)       # only this app's own pages may open a conversation
            return
        if mode == "owner":
            seller = await app.state.who_is(ws.cookies.get(COOKIE))
            if seller is None or not seller.get("consented"):
                # Taken and closed at once, so that the page is told why and can show the right screen.
                await ws.accept()
                await ws.close(code=NOT_SIGNED_IN if seller is None else NO_CONSENT)
                return
            seller_id, helper = seller["id"], seller.get("helper")
            # The guarded connection to the core reads these, exactly as it does for a page's request.
            SIGNED_IN.set(seller_id)
            HELPER.set(helper)
        else:
            seller_id, helper = ws.query_params.get("seller_id") or "", None
            if settings.admin_ready or not seller_id:
                # The console's own sign-in guards HTTP only, so a console that has one gets no socket.
                await ws.close(code=NOT_HERE)
                return
        await ws.accept()
        sending = asyncio.Lock()

        async def send(item: Any) -> None:
            async with sending:     # the reply's audio and an action's result can be ready at the same moment
                if isinstance(item, (bytes, bytearray)):
                    await ws.send_bytes(bytes(item))
                else:
                    await ws.send_text(json.dumps(item, ensure_ascii=False, default=str))

        push = getattr(app.state, "push", None)
        session = LiveSession(brain=svc.brain, seller_id=seller_id, send=send, live=live, lock=lock_for(seller_id),
                              usd_inr=settings.usd_inr, allow=allow, helper=helper,
                              notify=push.notify if push is not None and push.ready else None)

        async def listen(model: Any) -> None:
            began = time.monotonic()
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if time.monotonic() - began > max_seconds:
                    await send({"type": "error", "code": "too_long",
                                "text": "This conversation has been open a long time. Start a new one."})
                    return
                data = message.get("bytes")
                if data:
                    if len(data) <= MAX_CHUNK:
                        await model.send_audio(data)
                    continue
                try:
                    said = json.loads(message.get("text") or "{}")
                except ValueError:
                    continue
                if said.get("type") == "stop":
                    return
                if said.get("type") == "tapped" and isinstance(said.get("text"), str):
                    await session.tapped(said["text"])
                elif said.get("type") == "latency":
                    session.heard_to_voice(said.get("ms"))

        try:
            opened = await session.open()
            async with open_model(opened) as model:
                await send({"type": "ready", "language": opened["language"], "business": opened["business"],
                            "model": live.model})
                talk = asyncio.ensure_future(session.run(model))
                hear = asyncio.ensure_future(listen(model))
                # The monthly budget is checked after every reply, not only at the start: a conversation
                # that uses up the last of it ends there.
                spent = asyncio.ensure_future(session.over_budget.wait())
                done, pending = await asyncio.wait({talk, hear, spent}, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    if task.exception() is not None:
                        raise task.exception()
                if session.over_budget.is_set():
                    raise LiveProblem("budget", BUDGET_MESSAGES.get(session.language, BUDGET_MESSAGES["en"]))
        except LiveProblem as problem:
            await _say(send, {"type": "error", "code": problem.code, "text": str(problem)})
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ not in ("WebSocketDisconnect", "ConnectionClosedOK", "ConnectionClosedError"):
                logger.exception("a live conversation ended badly")
                await _say(send, {"type": "error", "code": "failed",
                                  "text": "The live voice stopped. Nothing half-done was saved. Try again."})
        finally:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass


async def _say(send: Any, event: dict[str, Any]) -> None:
    try:
        await send(event)
    except Exception:  # noqa: BLE001
        pass        # the page has gone; there is nobody to tell
