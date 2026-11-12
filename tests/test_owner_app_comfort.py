"""Large type kept on the phone; Today as cards or the day in time order; without a signal the last copy of a
screen is shown, marked, and a voice note waits on the phone, all wiped at log-out."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")
STATIC = Path(__file__).resolve().parent.parent / "channels" / "web" / "static"


async def test_todays_rows_carry_their_time(app, brain):
    seller = await make_seller(brain)
    shop = Caller(brain, seller)
    try:
        await shop("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
        await shop("remember_entity", kind="customer", name="Ravi", confidence=1.0)
        await shop("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 1}], due="today 5pm", confidence=1.0)
        # A time already past is refused, so the task is made for tomorrow and then moved to a minute ago:
        # the test then passes at any hour, and an overdue task still belongs on today's list.
        await shop("schedule_commitment", kind="task", title="Buy mustard", when="tomorrow 11am", confidence=1.0)
        async with app.db.admin_tx() as conn:
            await conn.execute("update commitments set due_at = now() - interval '1 minute',"
                               " remind_at = now() - interval '1 minute' where seller_id = $1 and title = 'Buy mustard'", seller)
        plan = await shop("compute", kind="today_plan")
        rows = plan["orders_due"] + plan["orders_overdue"]
        assert rows and all(r["at"] for r in rows)
        assert any(r["at"] for r in plan["reminders_and_tasks"] + plan["coming_up"])
    finally:
        await purge_seller(app, seller)


def test_the_app_keeps_the_last_copy_and_waits_with_voice_notes():
    office = (STATIC / "office.js").read_text(encoding="utf-8")
    chat = (STATIC / "chat.js").read_text(encoding="utf-8")
    assert '"bb.last:"' in office and 't("offline.earlier")' in office                  # the last copy, marked
    assert "function timeline(" in office and '"bb.todayView"' in office
    assert 'id: "large-type"' in office and 'classList.add("large")' in chat
    assert "async function keepForLater" in chat and 'window.addEventListener("online", sendWaiting)' in chat
    assert 'startsWith("bb.last:")' in chat and 'indexedDB.deleteDatabase("sahachar-waiting")' in chat   # wiped at log-out
    assert "html.large .view" in (STATIC / "ui.css").read_text(encoding="utf-8")
