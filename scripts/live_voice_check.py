"""One real conversation with the live model, without a microphone. COSTS MONEY: it opens a
live session, sends one typed line as if it were spoken, and receives a few seconds of speech.

    python scripts/live_voice_check.py                     the default line, in Telugu and English
    python scripts/live_voice_check.py "Ravi 500 ichadu"   your own line
    python scripts/live_voice_check.py --yes               the default line, then "avunu" to its question

It makes a throwaway business, runs the line through the same session code the app uses (the
same tools and checks), prints what happened and how long it took, and removes the business.
It answers one question: does the connection to the live model work with these settings?
What it cannot tell you is how the model hears a voice in a noisy shop; only talking to it can.
"""
from __future__ import annotations

import asyncio
import dataclasses
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from channels.brain_client import Brain  # noqa: E402
from channels.live import LiveSession, LiveSettings, gemini_connect  # noqa: E402
from mcp_server.server import build_server  # noqa: E402
from mcp_server.state import AppState, make_genai_client  # noqa: E402

LINE = "Lakshmi garu ki rendu kilo avakaya, dabbulu repu istaru."


async def main(line: str, then: str | None = None) -> int:
    live = LiveSettings.load()
    app = await AppState.create()
    brain = Brain(server=build_server(app))
    await brain.start()
    created = await brain.call("seller_create", {"phone": "+919900000042", "display_name": "Check",
                                                 "business_name": "Live Voice Check", "language": "te"})
    seller = created["seller_id"]
    bind = {"seller_id": seller}
    sound, events, began = 0, [], time.perf_counter()

    async def page(item: object) -> None:
        nonlocal sound
        if isinstance(item, (bytes, bytearray)):
            sound += len(item)
        else:
            events.append(item)
            if item["type"] == "turn":
                steps = ", ".join(f"{s['tool']}={s['status']} {s['ms']}ms" for s in item["steps"]) or "no tool"
                print(f"  heard: {item['heard']}")
                print(f"  said:  {item['said']}")
                print(f"  tools: {steps}")
                print(f"  first word {item['first_audio_ms']} ms | {item['timing']} | "
                      f"tokens {item['usage']['tokens_in']} in, {item['usage']['tokens_out']} out")
            elif item["type"] == "error":
                print(f"  {time.perf_counter() - began:5.1f}s  {item}")

    try:
        await brain.call("set_item", {"name": "Avakaya", "price_inr": 400, "unit": "kg", "confidence": 1.0}, **bind)
        await brain.call("remember_entity", {"kind": "customer", "name": "Lakshmi", "confidence": 1.0}, **bind)
        # The live model may be served somewhere other than the chat and embedding models (LIVE_LOCATION).
        where = dataclasses.replace(app.settings, vertex_location=live.location) if live.location else app.settings
        client = make_genai_client(where)
        if client is None:
            print("VERTEX_CREDENTIALS is not set, so there is no live model to reach.")
            return 2
        session = LiveSession(brain=brain, seller_id=seller, send=page, live=live, usd_inr=app.settings.usd_inr)
        opened = await session.open()
        print(f"model {live.model} at {live.location or app.settings.vertex_location}; {len(opened['tools'])} tools; "
              f"instructions {len(opened['instruction'])} characters")
        async with gemini_connect(client, opened, live) as model:
            print("connected")
            talk = asyncio.ensure_future(session.run(model))
            await session.handle({"type": "heard", "text": line})    # a typed line has no transcript of its own
            await model.send_text(line)
            for wanted, more in ((1, then), (2, None)):
                for _ in range(300):                                 # at most 30 seconds a turn
                    if sum(e["type"] == "turn" for e in events) >= wanted or talk.done():
                        break
                    await asyncio.sleep(0.1)
                if not more:
                    break
                await session.handle({"type": "heard", "text": more})
                await model.send_text(more)
            talk.cancel()
            await asyncio.gather(talk, return_exceptions=True)
        turn = next((e for e in events if e["type"] == "turn"), None)
        print(f"speech received: {sound / 48000:.1f} seconds")
        print("RESULT:", "a full turn came back" if turn else "no turn came back")
        return 0 if turn else 1
    finally:
        async with app.db.admin_tx() as conn:
            await conn.execute("select set_config('app.allow_purge', 'on', true)")
            await conn.execute("delete from sellers where id = $1", seller)
        await brain.stop()
        await app.close()


if __name__ == "__main__":
    words = [a for a in sys.argv[1:] if a != "--yes"]
    sys.exit(asyncio.run(main(" ".join(words) or LINE, "avunu" if "--yes" in sys.argv[1:] else None)))
