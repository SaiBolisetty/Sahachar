"""Time words beyond the basics: Hindi and Telugu days and periods, parts of the day,
clock markers, festival names. Pure functions, no database."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from mcp_server.timeparse import FESTIVAL_NOTE, FESTIVALS, WhenError, parse_when

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 11, 5, 14, 30, tzinfo=IST)  # a Thursday, as in test_units
JAN = datetime(2026, 1, 2, 10, 0, tzinfo=IST)  # a Friday at the start of the table


def at(year: int, month: int, day: int, hour: int = 9, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=IST)


@pytest.mark.parametrize("text, expected", [
    ("aaj", at(2026, 11, 5)),
    ("आज", at(2026, 11, 5)),
    ("parso", at(2026, 11, 7)),
    ("परसों", at(2026, 11, 7)),
    ("narso", at(2026, 11, 8)),
    ("नरसों", at(2026, 11, 8)),
    ("aaj hi", at(2026, 11, 5)),  # "today itself": a day word inside a short phrase still counts
])
def test_hindi_day_words(text, expected):
    got, had_time = parse_when(text, NOW)
    assert got == expected
    assert had_time is False


def test_kal_is_left_to_the_caller():
    for text in ("kal", "kal shaam", "कल"):
        with pytest.raises(WhenError):
            parse_when(text, NOW)


@pytest.mark.parametrize("text, expected", [
    # next week is the Monday of next week
    ("next week", at(2026, 11, 9)),
    ("agla hafta", at(2026, 11, 9)),
    ("agle hafte", at(2026, 11, 9)),
    ("agle hafte mein", at(2026, 11, 9)),
    ("अगले हफ़्ते", at(2026, 11, 9)),
    ("अगले हफ्ते", at(2026, 11, 9)),
    ("vachche vaaram", at(2026, 11, 9)),
    ("vache varam", at(2026, 11, 9)),
    ("వచ్చే వారం", at(2026, 11, 9)),
    # this week ends on Sunday
    ("this week", at(2026, 11, 8)),
    ("is hafte", at(2026, 11, 8)),
    ("ee vaaram", at(2026, 11, 8)),
    # weekend is the coming Saturday
    ("weekend", at(2026, 11, 7)),
    ("this weekend", at(2026, 11, 7)),
    ("hafte ke ant", at(2026, 11, 7)),
    ("hafte ke aakhir mein", at(2026, 11, 7)),
    ("varam chivara", at(2026, 11, 7)),
    ("vaaram chivarlo", at(2026, 11, 7)),
    ("next weekend", at(2026, 11, 14)),
    # next month is the first of it
    ("next month", at(2026, 12, 1)),
    ("agle mahine", at(2026, 12, 1)),
    ("अगले महीने", at(2026, 12, 1)),
    ("vachche nela", at(2026, 12, 1)),
    ("వచ్చే నెల", at(2026, 12, 1)),
    # end of month is its last day
    ("end of month", at(2026, 11, 30)),
    ("month end", at(2026, 11, 30)),
    ("is mahine ke ant tak", at(2026, 11, 30)),
    ("mahine ke aakhir", at(2026, 11, 30)),
    ("इस महीने के अंत तक", at(2026, 11, 30)),
    ("ee nela chivara", at(2026, 11, 30)),
    ("nelaakhari", at(2026, 11, 30)),
    ("nelakhari lopu", at(2026, 11, 30)),
    ("నెలాఖరి", at(2026, 11, 30)),
    # a weekday inside a week phrase
    ("agle hafte somvaar", at(2026, 11, 9)),
    ("next week friday", at(2026, 11, 13)),
    ("vachche vaaram shukravaram", at(2026, 11, 13)),
    ("is hafte shukravaar", at(2026, 11, 6)),
])
def test_period_words(text, expected):
    got, had_time = parse_when(text, NOW)
    assert got == expected
    assert had_time is False


def test_period_words_with_a_time_of_day():
    assert parse_when("agle hafte subah", NOW) == (at(2026, 11, 9, 9), True)
    assert parse_when("nelaakhari sayantram", NOW) == (at(2026, 11, 30, 18), True)
    assert parse_when("end of month 5pm", NOW) == (at(2026, 11, 30, 17), True)


@pytest.mark.parametrize("text, expected", [
    ("somvaar", at(2026, 11, 9)), ("somwar", at(2026, 11, 9)), ("सोमवार", at(2026, 11, 9)),
    ("mangalvaar", at(2026, 11, 10)), ("मंगलवार", at(2026, 11, 10)),
    ("budhvaar", at(2026, 11, 11)), ("बुधवार", at(2026, 11, 11)),
    ("guruvaar", at(2026, 11, 12)), ("brihaspativaar", at(2026, 11, 12)), ("गुरुवार", at(2026, 11, 12)),
    ("shukravaar ko", at(2026, 11, 6)), ("शुक्रवार", at(2026, 11, 6)),
    ("shanivaar", at(2026, 11, 7)), ("शनिवार", at(2026, 11, 7)),
    ("ravivaar", at(2026, 11, 8)), ("itvaar", at(2026, 11, 8)), ("रविवार", at(2026, 11, 8)), ("इतवार", at(2026, 11, 8)),
    ("somavaram", at(2026, 11, 9)), ("సోమవారం", at(2026, 11, 9)),
    ("mangalavaram", at(2026, 11, 10)), ("మంగళవారం", at(2026, 11, 10)),
    ("budhavaram", at(2026, 11, 11)), ("బుధవారం", at(2026, 11, 11)),
    ("guruvaram", at(2026, 11, 12)), ("గురువారం", at(2026, 11, 12)),
    ("shukravaram", at(2026, 11, 6)), ("sukravaram ki", at(2026, 11, 6)), ("శుక్రవారం", at(2026, 11, 6)),
    ("shanivaram", at(2026, 11, 7)), ("శనివారం", at(2026, 11, 7)),
    ("aadivaram", at(2026, 11, 8)), ("adivaaram", at(2026, 11, 8)), ("ఆదివారం", at(2026, 11, 8)),
])
def test_weekday_names(text, expected):
    got, had_time = parse_when(text, NOW)
    assert got == expected
    assert had_time is False


@pytest.mark.parametrize("text, expected", [
    # Telugu
    ("repu podduna", at(2026, 11, 6, 9)),
    ("repu udayam", at(2026, 11, 6, 9)),
    ("repu madhyahnam", at(2026, 11, 6, 13)),
    ("repu sayantram", at(2026, 11, 6, 18)),
    ("repu ratri", at(2026, 11, 6, 20)),
    ("రేపు సాయంత్రం", at(2026, 11, 6, 18)),
    ("ఎల్లుండి ఉదయం", at(2026, 11, 7, 9)),
    # Hindi
    ("parso subah", at(2026, 11, 7, 9)),
    ("parso dopahar", at(2026, 11, 7, 13)),
    ("parso shaam", at(2026, 11, 7, 18)),
    ("parso raat", at(2026, 11, 7, 20)),
    ("aaj raat", at(2026, 11, 5, 20)),
    ("आज रात", at(2026, 11, 5, 20)),
    ("परसों शाम", at(2026, 11, 7, 18)),
    # English
    ("tomorrow morning", at(2026, 11, 6, 9)),
    ("tomorrow afternoon", at(2026, 11, 6, 13)),
    ("tomorrow evening", at(2026, 11, 6, 18)),
    ("tomorrow night", at(2026, 11, 6, 20)),
    ("sunday morning", at(2026, 11, 8, 9)),
    ("somvaar shaam ko", at(2026, 11, 9, 18)),
])
def test_parts_of_day_set_the_hour(text, expected):
    got, had_time = parse_when(text, NOW)
    assert got == expected
    assert had_time is True


@pytest.mark.parametrize("text, expected", [
    ("shaam 6 baje", at(2026, 11, 5, 18)),  # 18:00 today is still ahead of 14:30
    ("subah 10 baje", at(2026, 11, 6, 10)),  # 10:00 today has passed, so tomorrow
    ("kal shaam 6 baje", None),  # kal stays ambiguous even with a time
    ("repu sayantram 6 gantalaku", at(2026, 11, 6, 18)),
    ("repu dopahar 2 baje", at(2026, 11, 6, 14)),
    ("parso raat 9 baje", at(2026, 11, 7, 21)),
    ("tomorrow evening 6pm", at(2026, 11, 6, 18)),
    ("tomorrow morning 11am", at(2026, 11, 6, 11)),
    ("tomorrow evening 6:30", at(2026, 11, 6, 18, 30)),
])
def test_clock_markers(text, expected):
    if expected is None:
        with pytest.raises(WhenError):
            parse_when(text, NOW)
        return
    got, had_time = parse_when(text, NOW)
    assert got == expected
    assert had_time is True


def test_before_and_after_words_do_not_break_plain_days():
    assert parse_when("repu lopu", NOW)[0] == at(2026, 11, 6)
    assert parse_when("before sunday", NOW)[0] == at(2026, 11, 7)   # the day before
    assert parse_when("repu tarvata", NOW)[0] == at(2026, 11, 7)
    assert parse_when("sunday ke baad", NOW)[0] == at(2026, 11, 9)
    assert parse_when("day after tomorrow", NOW)[0] == at(2026, 11, 7)


@pytest.mark.parametrize("text, expected", [
    ("diwali", at(2026, 11, 8)),
    ("Diwali ki", at(2026, 11, 8)),
    ("Diwali ki mundu", at(2026, 11, 7)),
    ("diwali se pehle", at(2026, 11, 7)),
    ("before diwali", at(2026, 11, 7)),
    ("diwali ke din", at(2026, 11, 8)),
    ("deepavali roju", at(2026, 11, 8)),
    ("दिवाली से पहले", at(2026, 11, 7)),
    ("दीपावली", at(2026, 11, 8)),
    ("దీపావళి", at(2026, 11, 8)),
    ("diwali ke baad", at(2026, 11, 9)),
    ("deepavali 2027", at(2027, 10, 29)),
    ("christmas", at(2026, 12, 25)),
    ("bada din", at(2026, 12, 25)),
    ("sankranti", at(2027, 1, 15)),
    ("pongal", at(2027, 1, 15)),
    ("republic day", at(2027, 1, 26)),
    ("holi", at(2027, 3, 22)),
    ("ramzan", at(2027, 3, 10)),
    ("eid se pehle", at(2027, 3, 9)),
    ("ugadi", at(2027, 4, 7)),
    ("independence day", at(2027, 8, 15)),
    ("vinayaka chavithi", at(2027, 9, 4)),
    ("ganesh chaturthi", at(2027, 9, 4)),
    ("dasara", at(2027, 10, 9)),
    ("dussehra", at(2027, 10, 9)),
    ("दशहरा", at(2027, 10, 9)),
])
def test_festivals_from_november_2026(text, expected):
    result = parse_when(text, NOW)
    got, had_time = result
    assert got == expected
    assert had_time is False
    assert result.note == FESTIVAL_NOTE


@pytest.mark.parametrize("text, expected", [
    ("sankranti", at(2026, 1, 14)),
    ("republic day", at(2026, 1, 26)),
    ("holi", at(2026, 3, 4)),
    ("eid", at(2026, 3, 21)),
    ("ugadi", at(2026, 3, 19)),
    ("independence day", at(2026, 8, 15)),
    ("vinayaka chavithi", at(2026, 9, 14)),
    ("dasara", at(2026, 10, 20)),
    ("diwali", at(2026, 11, 8)),
    ("christmas", at(2026, 12, 25)),
])
def test_festivals_from_january_2026(text, expected):
    got, _ = parse_when(text, JAN)
    assert got == expected


def test_festival_with_a_time_of_day():
    result = parse_when("diwali ki raat", NOW)
    assert result == (at(2026, 11, 8, 20), True)
    assert result.note == FESTIVAL_NOTE
    assert parse_when("diwali shaam 7 baje", NOW)[0] == at(2026, 11, 8, 19)


def test_note_is_only_set_for_festivals():
    plain = parse_when("tomorrow", NOW)
    assert plain.note is None
    when, had_time = plain  # still unpacks as the pair callers expect
    assert when == at(2026, 11, 6) and had_time is False
    assert parse_when("+3d", NOW).note is None
    assert parse_when("2026-11-12", NOW).note is None


def test_festival_outside_the_table():
    late = datetime(2028, 1, 2, 10, 0, tzinfo=IST)
    with pytest.raises(WhenError):
        parse_when("diwali", late)
    assert parse_when("christmas", late)[0] == at(2028, 12, 25)  # fixed date, any year
    assert parse_when("independence day", late)[0] == at(2028, 8, 15)


def test_festival_table_shape():
    assert set(FESTIVALS) == {
        "sankranti", "republic_day", "ugadi", "holi", "eid", "independence_day",
        "ganesh_chaturthi", "dasara", "diwali", "christmas",
    }
    for key, years in FESTIVALS.items():
        assert set(years) == {2026, 2027}, key
        for year, day in years.items():
            assert day.year == year, key


@pytest.mark.parametrize("text, expected", [
    ("12 tarikh", at(2026, 11, 12)),
    ("12 tarikh ko", at(2026, 11, 12)),
    ("12 tedi", at(2026, 11, 12)),
    ("2 tarikh", at(2026, 12, 2)),  # the 2nd has passed this month
    ("12 तारीख", at(2026, 11, 12)),
])
def test_day_of_month_by_number(text, expected):
    got, had_time = parse_when(text, NOW)
    assert got == expected
    assert had_time is False


@pytest.mark.parametrize("text, expected", [
    ("Sankranti ki mundu", at(2027, 1, 14)),          # the day before the festival
    ("Sankranti kante mundu", at(2027, 1, 14)),
    ("Diwali se pehle", at(2026, 11, 7)),
    ("दिवाली से पहले", at(2026, 11, 7)),
    ("before Christmas", at(2026, 12, 24)),
    ("Sunday ki mundu", at(2026, 11, 7)),             # NOW is Thursday 5 Nov; Sunday 8th; the day before is Saturday
    ("Sankranti tarvata", at(2027, 1, 16)),
    ("Diwali lopu", at(2026, 11, 8)),                 # "by Diwali" is a deadline, not a shift
])
def test_before_a_day_is_the_day_before(text, expected):
    got, _ = parse_when(text, NOW)
    assert got == expected


def test_upcoming_festivals_lists_what_is_near_in_order():
    from datetime import date
    from mcp_server.timeparse import upcoming_festivals
    ahead = upcoming_festivals(date(2026, 11, 9))
    assert [n for n, _ in ahead] == ["Christmas", "Sankranti", "Republic Day"]
    assert ahead[0][1] == date(2026, 12, 25)
    assert upcoming_festivals(date(2026, 11, 9), days=10) == []
    assert upcoming_festivals(date(2026, 11, 8))[0] == ("Diwali", date(2026, 11, 8))   # today counts
