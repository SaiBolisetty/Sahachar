"""Turning "tomorrow", "repu", "sunday 6pm", "+3d" or an ISO date into a real datetime.

The model is told to pass the owner's relative words through unchanged. The arithmetic
happens here, in the seller's timezone, so a date is never the model's guess.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from dateutil import parser as dateparser


class WhenError(ValueError):
    pass


_DAY_WORDS = {
    # English
    "today": 0, "tonight": 0, "tomorrow": 1, "tmrw": 1, "yesterday": -1,
    "day after tomorrow": 2, "day_after_tomorrow": 2, "dayaftertomorrow": 2, "overmorrow": 2,
    # Telugu (romanised and script)
    "ivala": 0, "ivvala": 0, "ee roju": 0, "eeroju": 0, "ee rojuu": 0, "nedu": 0,
    "repu": 1, "reepu": 1, "ellundi": 2, "yellundi": 2, "ninna": -1, "monna": -2,
    "ఈరోజు": 0, "ఈ రోజు": 0, "ఇవాళ": 0, "నేడు": 0, "రేపు": 1, "ఎల్లుండి": 2, "నిన్న": -1, "మొన్న": -2,
    # Hindi (romanised and script). "kal" is ambiguous in Hindi and is left to the caller.
    "aaj": 0, "aj": 0, "parso": 2, "parson": 2,
    "आज": 0, "परसों": 2,
}

_WEEKDAYS = {
    "monday": 0, "mon": 0, "somavaram": 0, "somvar": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "mangalavaram": 1, "mangalvar": 1,
    "wednesday": 2, "wed": 2, "budhavaram": 2, "budhvar": 2,
    "thursday": 3, "thu": 3, "thurs": 3, "guruvaram": 3, "guruvar": 3,
    "friday": 4, "fri": 4, "sukravaram": 4, "shukravaram": 4, "shukravar": 4,
    "saturday": 5, "sat": 5, "sanivaram": 5, "shanivaram": 5, "shanivar": 5,
    "sunday": 6, "sun": 6, "aadivaram": 6, "adivaram": 6, "ravivar": 6,
}

_PARTS_OF_DAY = {
    "morning": 9, "udayam": 9, "poddunna": 9, "subah": 9,
    "noon": 12, "afternoon": 14, "madhyanam": 14, "dopahar": 14,
    "evening": 18, "sayantram": 18, "saayantram": 18, "shaam": 18,
    "night": 20, "tonight": 20, "ratri": 20, "raatri": 20, "raat": 20,
}

_REL = re.compile(r"^(?:\+|in\s+)(\d+)\s*(m|min|mins|minutes?|h|hr|hrs|hours?|d|days?|w|weeks?)$")
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b")
_ISOISH = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _extract_time(text: str) -> tuple[time | None, str]:
    """Pull an explicit clock time or a part-of-day word out of the text."""
    for word, hour in _PARTS_OF_DAY.items():
        if re.search(rf"\b{re.escape(word)}\b", text):
            rest = re.sub(rf"\b{re.escape(word)}\b", " ", text).strip()
            m = _TIME.search(rest)
            if m and (m.group(2) or m.group(3)):
                h = int(m.group(1))
                if h < 12 and hour >= 12 and not m.group(3):
                    h += 12
                return time(h % 24, int(m.group(2) or 0)), _TIME.sub(" ", rest, count=1).strip()
            return time(hour, 0), rest
    m = _TIME.search(text)
    if m and (m.group(2) or m.group(3)):
        h, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if ampm == "pm" and h < 12:
            h += 12
        if ampm == "am" and h == 12:
            h = 0
        if h > 23 or minute > 59:
            raise WhenError(f"'{m.group(0)}' is not a valid time")
        return time(h, minute), (text[: m.start()] + " " + text[m.end():]).strip()
    return None, text


def parse_when(text: str, now: datetime, default_hour: int = 9) -> tuple[datetime, bool]:
    """Returns (aware datetime in now's timezone, whether a clock time was given).

    Accepts ISO dates and datetimes, relative offsets ("+3d", "in 2 hours"), day words in
    English, Telugu and Hindi, and weekday names. A bare day gets `default_hour`.
    """
    tz = now.tzinfo or ZoneInfo("Asia/Kolkata")
    raw = (text or "").strip()
    if not raw:
        raise WhenError("no time given")
    low = re.sub(r"\s+", " ", raw.lower().replace(",", " ").replace(" at ", " ").replace("_", " ")).strip()

    if _ISOISH.match(low):
        try:
            dt = dateparser.isoparse(raw.replace(" ", "T", 1) if "T" not in raw and len(raw) > 10 else raw)
        except ValueError as e:
            raise WhenError(f"could not read '{raw}' as a date") from e
        had_time = len(raw) > 10
        if not had_time:
            dt = datetime.combine(dt.date(), time(default_hour, 0))
        return (dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)), had_time

    m = _REL.match(low)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0]
        if unit == "m":
            return now + timedelta(minutes=n), True
        if unit == "h":
            return now + timedelta(hours=n), True
        days = n * 7 if unit == "w" else n
        return datetime.combine((now + timedelta(days=days)).date(), time(default_hour, 0), tz), False

    clock, rest = _extract_time(low)
    rest = re.sub(r"\b(next|this|on|coming|ki|ku|ko)\b", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip()

    day: date | None = None
    if rest in _DAY_WORDS:
        day = (now + timedelta(days=_DAY_WORDS[rest])).date()
    elif rest in _WEEKDAYS:
        ahead = (_WEEKDAYS[rest] - now.weekday()) % 7
        day = (now + timedelta(days=ahead or 7)).date()
    elif rest == "" and clock is not None:
        day = now.date()
        if datetime.combine(day, clock, tz) <= now:
            day = day + timedelta(days=1)
    elif rest:
        for words, offset in _DAY_WORDS.items():
            if re.search(rf"(^|\s){re.escape(words)}($|\s)", rest):
                day = (now + timedelta(days=offset)).date()
                break
        if day is None:
            try:
                parsed = dateparser.parse(rest, default=datetime(now.year, now.month, now.day), dayfirst=True)
                day = parsed.date()
                if day < now.date() and str(now.year) not in rest:
                    day = day.replace(year=day.year + 1)
            except (ValueError, OverflowError) as e:
                raise WhenError(
                    f"could not understand the time '{raw}'. Use words like today, tomorrow, "
                    "sunday, +3d, or a date like 2026-11-07 18:00"
                ) from e
    if day is None:
        raise WhenError(f"could not understand the time '{raw}'")
    return datetime.combine(day, clock or time(default_hour, 0), tz), clock is not None


def parse_day(text: str, now: datetime) -> date:
    return parse_when(text, now)[0].date()


def human(dt: datetime, now: datetime | None = None, with_time: bool = True) -> str:
    """'Fri 6 Nov, 9:00 AM' with a today/tomorrow hint when it helps."""
    label = f"{dt.strftime('%a')} {dt.day} {dt.strftime('%b')}"
    if now is not None:
        delta = (dt.date() - now.date()).days
        hint = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(delta)
        if hint:
            label = f"{hint}, {label}"
        if dt.year != now.year:
            label += f" {dt.year}"
    if with_time:
        label += f", {dt.strftime('%I:%M %p').lstrip('0')}"
    return label
