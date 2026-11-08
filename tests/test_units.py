"""Pure functions: time words, cross-script folding, schema cleaning."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from mcp_server.registry import REGISTRY, clean_schema
from mcp_server.timeparse import WhenError, human, parse_when
from mcp_server.util import best_mention, fold, inr, romanise

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 11, 5, 14, 30, tzinfo=IST)  # a Thursday


@pytest.mark.parametrize("text, expected, had_time", [
    ("tomorrow", datetime(2026, 11, 6, 9, 0, tzinfo=IST), False),
    ("repu", datetime(2026, 11, 6, 9, 0, tzinfo=IST), False),
    ("రేపు", datetime(2026, 11, 6, 9, 0, tzinfo=IST), False),
    ("ellundi", datetime(2026, 11, 7, 9, 0, tzinfo=IST), False),
    ("repu sayantram", datetime(2026, 11, 6, 18, 0, tzinfo=IST), True),
    ("tomorrow 6pm", datetime(2026, 11, 6, 18, 0, tzinfo=IST), True),
    ("today 18:30", datetime(2026, 11, 5, 18, 30, tzinfo=IST), True),
    ("sunday", datetime(2026, 11, 8, 9, 0, tzinfo=IST), False),
    ("thursday", datetime(2026, 11, 12, 9, 0, tzinfo=IST), False),  # today is Thursday: the next one
    ("+3d", datetime(2026, 11, 8, 9, 0, tzinfo=IST), False),
    ("in 2 hours", datetime(2026, 11, 5, 16, 30, tzinfo=IST), True),
    ("2026-11-12", datetime(2026, 11, 12, 9, 0, tzinfo=IST), False),
    ("2026-11-12 17:45", datetime(2026, 11, 12, 17, 45, tzinfo=IST), True),
    ("aaj", datetime(2026, 11, 5, 9, 0, tzinfo=IST), False),
    ("parso", datetime(2026, 11, 7, 9, 0, tzinfo=IST), False),
    ("12 nov", datetime(2026, 11, 12, 9, 0, tzinfo=IST), False),
])
def test_parse_when(text, expected, had_time):
    got, time_given = parse_when(text, NOW)
    assert got == expected
    assert time_given is had_time


def test_parse_when_rejects_nonsense():
    with pytest.raises(WhenError):
        parse_when("when the mangoes ripen", NOW)


def test_human_dates():
    assert human(datetime(2026, 11, 6, 9, 0, tzinfo=IST), NOW) == "tomorrow, Fri 6 Nov, 9:00 AM"
    assert human(datetime(2026, 11, 12, 18, 0, tzinfo=IST), NOW, with_time=False) == "Thu 12 Nov"


def test_romanise_and_fold_cross_script():
    assert romanise("రేపు") == "repu"
    assert fold("సునీత") == fold("Sunitha") == fold("sunita")
    assert fold("साई") == fold("Sai")
    assert fold("సాయి") == fold("Sai")
    assert fold("Lakshmi") == fold("లక్ష్మి")


@pytest.mark.parametrize("utterance, names, hit", [
    ("repu sai ki naaku dabbulu ivvalsinavi gurthu chey", ["Sai Kumar", "sai"], True),
    ("రేపు సునీతకి రెండు పెద్ద డబ్బాలు", ["Sunitha"], True),
    ("sunithaki rendu avakaya", ["Sunitha"], True),
    ("sunitha akka ki cheppu", ["Sunitha", "sunitha akka"], True),
    ("ravi garu vachadu", ["Ravi"], True),
    ("eeroju orders enni", ["Sunitha"], False),
    ("saira banu called", ["Sai"], False),
])
def test_mentions(utterance, names, hit):
    score, _ = best_mention(names, fold(utterance).split())
    assert (score >= 0.75) is hit, score


def test_money_format():
    assert inr(1200) == "₹1,200"
    assert inr("760.50") == "₹760.50"


def test_schemas_are_flat_and_typed():
    import mcp_server.tools  # noqa: F401

    assert len(REGISTRY) >= 30
    for name, spec in REGISTRY.items():
        schema = spec.input_schema()
        text = str(schema)
        assert "$ref" not in text and "$defs" not in text, name
        assert not isinstance(schema.get("title"), str), name  # pydantic's display titles are stripped
        assert schema["type"] == "object", name
        for prop, definition in schema["properties"].items():
            assert "type" in definition or "anyOf" in definition or "enum" in definition, f"{name}.{prop}"


def test_clean_schema_collapses_optional():
    from pydantic import BaseModel

    class Inner(BaseModel):
        a: int

    class Outer(BaseModel):
        maybe: str | None = None
        inner: Inner
        many: list[Inner] = []

    schema = clean_schema(Outer.model_json_schema())
    assert schema["properties"]["maybe"] == {"type": "string"}
    assert schema["properties"]["inner"]["properties"]["a"] == {"type": "integer"}
    assert schema["properties"]["many"]["items"]["properties"]["a"] == {"type": "integer"}


def test_amount_guard_helpers():
    from channels.agent import amounts_in, numbers_in

    assert amounts_in("Sai Kumar ki ₹1,260 order save chesanu") == {"1260"}
    assert amounts_in("total 1200 rupees, delivery Rs. 60") == {"1200", "60"}
    assert amounts_in("సునీత 760 రూపాయలు పంపింది") == {"760"}
    assert amounts_in("Repu 9:00 AM ki, Nov 6 na gurthu chestanu") == set()
    known = numbers_in('{"total_inr": 1200, "delivery": "60.00", "subtotal_inr": 1140}')
    assert known >= {"1200", "60", "1140"}
    assert amounts_in("₹1,200 (delivery ₹60 tho kalipi)") <= known
    assert amounts_in("₹1,260") - known == {"1260"}


def test_reply_style_follows_the_owners_script():
    from channels.agent import reply_style

    assert "Telugu script" in reply_style("రేపు సునీతకి పంపాలి", "te")
    assert "Devanagari script" in reply_style("कल सुनीता को भेजना है", "hi")
    latin = reply_style("repu Sai ki gurthu chey", "te")
    assert "Latin letters only" in latin and "Do not use Telugu script" in latin
    assert reply_style("who owes me money", "en") == "The owner wrote in English. Reply in English."


def test_estimates_are_told_apart_from_stated_amounts():
    from channels.agent import estimate_note, mark_estimates, split_amounts

    # An amount stated as fact is checked against the records. One marked ~ is the assistant's own.
    assert split_amounts("Sai Kumar ₹1,200 ivvali") == ({"1200"}, set())
    assert split_amounts("Blouse ki usually ~₹400 to ~₹800") == (set(), {"400", "800"})
    assert split_amounts("usually ~₹300 nunchi ₹500, mee price ₹450") == ({"450"}, {"300", "500"})
    assert split_amounts("~₹400-₹800 untundi") == (set(), {"400", "800"})
    assert split_amounts("around ~ 500 rupees") == (set(), {"500"})
    # A second figure after ordinary words is a statement again, not part of the range.
    assert split_amounts("~₹400 untundi. Lakshmi ₹900 ivvali") == ({"900"}, {"400"})

    assert mark_estimates("usually ₹400-₹800, mee price ₹450", {"400", "800"}) == "usually ~₹400-~₹800, mee price ₹450"
    assert mark_estimates("already ~₹400", {"400"}) == "already ~₹400"
    assert "~" in estimate_note("te", None) and "~" in estimate_note("te", "Telugu")
    assert estimate_note("ta", None).startswith("(Amounts marked ~")


def test_replies_are_plain_text():
    from channels.agent import tidy

    assert tidy("total **₹900** avutundi") == "total ₹900 avutundi"
    assert tidy("* okati\n* rendu") == "- okati\n- rendu"
    assert tidy("2 * 180 = 360") == "2 * 180 = 360"


def test_calculate_only_ever_does_arithmetic():
    from decimal import Decimal

    from mcp_server.registry import ToolProblem
    from mcp_server.tools.compute_tools import evaluate

    assert evaluate("2.5 * 180 + 450") == ("2.5 * 180 + 450", Decimal("900.00"))
    assert evaluate("₹180 × 2.5")[1] == Decimal("450.00")
    assert evaluate("450 x 3")[1] == Decimal("1350.00")
    assert evaluate("round(1000 / 3, 2)")[1] == Decimal("333.33")
    assert evaluate("(1200 - 200) * 18 / 100")[1] == Decimal("180.00")
    for bad in ("1,200 * 2", "450 + 18%", "__import__('os')", "open('x')", "10 / 0", "9 ** 9", "a + 1", ""):
        with pytest.raises(ToolProblem):
            evaluate(bad)
