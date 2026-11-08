"""A live end-to-end check against Vertex AI and Sarvam, using a throwaway business.

It talks to the assistant the way an owner would, in romanised Telugu and in Telugu script,
prints what the assistant did, and checks the database afterwards. Costs a few paise.

Usage:  .venv/Scripts/python scripts/live_check.py [--keep] [--voice]
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from channels.agent import Agent  # noqa: E402
from channels.brain_client import Brain  # noqa: E402
from channels.speech import Speech  # noqa: E402
from mcp_server.server import build_server  # noqa: E402
from mcp_server.state import AppState  # noqa: E402

SCRIPT = [
    "Naa business lo mango pickle 500g 380 rupees, mango pickle 250g 200 rupees ki ammutanu",
    "Sunitha ki rendu pedda mango dabbalu kavali, aadivaram ki",
    "Sai Kumar ki moodu 500g mango pickle, delivery 60 rupees",
    "Sai Priya ane inko customer kuda undi, aame Kukatpally lo untundi",
    "Ramesh naaku mamidikayalu supply chestadu. Ninna 10 kg techadu, 600 rupees icchanu",
    "repu Sai ki naaku dabbulu ivvalsinavi adi okasari gurthu chey",
    "nenu repu orders teskonu",
    "evaru naaku enta ivvali?",
    "సునీత 760 రూపాయలు యూపీఐ లో పంపింది",
    "Sunitha ki WhatsApp lo bill pampu",
]


def show(result: dict) -> None:
    print(f"\n  OWNER: {result['text']}")
    for s in result["steps"]:
        args = json.dumps(s["args"], ensure_ascii=False)
        print(f"    -> {s['tool']}({args[:150]}) = {s['status']}" + (f": {s['summary']}" if s.get("summary") else ""))
    print(f"  ASSISTANT: {result['reply']}")
    u = result["usage"]
    print(f"    [{u['llm_calls']} model calls, {u['tokens_in']}+{u['tokens_out']} tokens, ₹{u['cost_inr']}, {u['ms']} ms]")


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="keep the demo business instead of deleting it")
    parser.add_argument("--voice", action="store_true", help="also round-trip one sentence through Sarvam TTS and STT")
    parser.add_argument("--name", default="Sai Pickles (live check)")
    args = parser.parse_args()

    app = await AppState.create()
    brain = Brain(server=build_server(app))
    await brain.start()
    agent = Agent(app.settings, brain, app.chat)
    speech = Speech(app.settings)
    print(f"model={app.settings.gemini_model} embeddings={app.settings.embedding_model} vertex={agent.ready} sarvam={speech.ready}")
    if not agent.ready:
        print("Vertex AI is not configured.")
        return 1

    import secrets
    phone = "+9198" + "".join(secrets.choice("0123456789") for _ in range(8))
    created = await brain.call("seller_create", {"phone": phone, "display_name": "Sai", "business_name": args.name, "language": "te"})
    seller = created["seller_id"]
    failures: list[str] = []
    try:
        for line in SCRIPT:
            result = await agent.run_turn(seller, line, channel="web")
            show(result)
            for c in result["confirmations"]:
                print(f"    (owner taps yes on: {c['question']})")
                done = await brain.call("confirm", {"proposal_id": c["proposal_id"], "answer": "yes"}, seller_id=seller, channel="web")
                print(f"       = {done.get('status')}: {done.get('summary')}")

        if args.voice and speech.ready:
            sentence = "రేపు సునీతకి ఒక చిన్న మామిడి డబ్బా పంపాలి"
            wav = await speech.synthesize(sentence, "te")
            heard = await speech.transcribe(wav, "check.wav", "audio/wav", "te")
            print(f"\n  VOICE: spoke {len(wav)} bytes of WAV for: {sentence}\n         heard back ({heard['ms']} ms, {heard['language']}): {heard['text']}")
            show(await agent.run_turn(seller, heard["text"], channel="web", stt=heard))

        await app.drain()
        graph = await brain.call("inspect_graph", {}, seller_id=seller)
        names = {n["id"]: n["name"] for n in graph["nodes"]}
        print("\n  GRAPH NODES:", ", ".join(f"{n['name']} ({n['kind']})" for n in graph["nodes"]))
        print("  GRAPH EDGES:", "; ".join(f"{names[e['from_entity_id']]} -{e['relation']}-> {names[e['to_entity_id']]}" for e in graph["edges"]))
        print("  LAYERS:", {k: v for k, v in graph["layers"].items() if v})
        pending = await brain.call("compute", {"kind": "pending"}, seller_id=seller)
        print("  PENDING:", pending.get("says"), pending.get("by_person"))

        people = {n["name"] for n in graph["nodes"] if n["kind"] == "person"}
        items = {n["name"] for n in graph["nodes"] if n["kind"] == "item"}
        checks = {
            "two products saved": len(items) >= 2,
            "Sunitha, Sai Kumar, Sai Priya, Ramesh are nodes": {"Sunitha", "Sai Kumar", "Sai Priya", "Ramesh"} <= people,
            "two orders exist": graph["layers"]["orders"] >= 2,
            "a reminder is open": graph["layers"]["reminders_open"] >= 1,
            "tomorrow is marked closed": graph["layers"]["calendar_marks"] >= 1,
            "money was recorded": graph["layers"]["ledger_rows"] >= 2,
            "a capability request was logged": graph["layers"]["capability_requests"] >= 1,
            "nodes are embedded": graph["layers"]["nodes_embedded"] >= 4,
        }
        print()
        for label, ok in checks.items():
            print(f"  [{'ok' if ok else 'FAIL'}] {label}")
            if not ok:
                failures.append(label)
    finally:
        if args.keep:
            print(f"\n  kept business {seller} ({args.name})")
        else:
            async with app.db.admin_tx() as conn:
                await conn.execute("select set_config('app.allow_purge', 'on', true)")
                await conn.execute("delete from sellers where id = $1", seller)
        await speech.close()
        await brain.stop()
        await app.close()
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
