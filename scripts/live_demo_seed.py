"""A made-up business to record the live voice demo with. Free: no model is called.

    python scripts/live_demo_seed.py            make "Padma Pickles" and print the two sign-in links
    python scripts/live_demo_seed.py --remove   take it away again, with everything said to it

It has what the demo needs: priced products, known customers (two of them called Sai, so that a
bare "Sai" has to be asked about), a supplier, and a helper, Kumar, who may take orders and
nothing else. Open the first link on the owner's phone and the second on another phone or in a
private window; each asks for a PIN of your choosing.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from channels.brain_client import Brain  # noqa: E402
from mcp_server.server import build_server  # noqa: E402
from mcp_server.state import AppState  # noqa: E402

PHONE, HELPER_PHONE = "+919900000077", "9900000078"


async def main(remove: bool) -> int:
    app = await AppState.create()
    brain = Brain(server=build_server(app))
    await brain.start()
    try:
        async with app.db.admin_tx() as conn:
            existing = await conn.fetchval("select id from sellers where phone = $1", PHONE)
            if existing is not None:
                await conn.execute("select set_config('app.allow_purge', 'on', true)")
                await conn.execute("delete from sellers where id = $1", existing)
                print("Removed the demo business that was there.")
        if remove:
            return 0
        from channels.web.demo import seed

        made = await seed(brain, phone=PHONE, helper_phone=HELPER_PHONE, records=False)
        seller, helper = made["seller_id"], {"link": made["helper_link"]}
        # Ravi already owes: an earlier order, part paid. So a new order from him has something to say.
        for tool, args in (("record_order", {"customer": "Ravi", "lines": [{"item": "Avakaya", "qty": 3}], "confidence": 1.0}),
                           ("record_money", {"direction": "in", "amount_inr": 500, "counterparty": "Ravi", "confidence": 1.0})):
            await brain.call(tool, args, seller_id=seller)
        owner = (await brain.call("owner_invite", {"seller_id": seller}))["invite"]
        base = (app.settings.owner_url or f"http://{app.settings.owner_host}:{app.settings.owner_port}").rstrip("/")
        print("Padma Pickles is ready.")
        print(f"  Owner (Padma):   {base}/join/{owner}")
        print(f"  Helper (Kumar):  {helper.get('link')}")
        print(f"  Live voice, once signed in: {base}/live")
        print(f"  Afterwards: python scripts/live_report.py {PHONE}")
        return 0
    finally:
        await brain.stop()
        await app.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main("--remove" in sys.argv[1:])))
