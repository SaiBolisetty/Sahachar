"""Turning "tomorrow", "repu", "agle hafte", "sunday 6pm", "Diwali se pehle", "+3d" or an
ISO date into a real datetime.

The model is told to pass the owner's relative words through unchanged. The arithmetic
happens here, in the seller's timezone, so a date is never the model's guess.
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from itertools import product
from typing import TypeVar
from zoneinfo import ZoneInfo

from dateutil import parser as dateparser

_T = TypeVar("_T")


class WhenError(ValueError):
    pass


class When(tuple):
    """What parse_when returns: the (datetime, had_time) pair callers already unpack, plus a
    `note` for the ones that want to show a caveat, such as "festival date, check"."""

    note: str | None

    def __new__(cls, when: datetime, had_time: bool, note: str | None = None) -> "When":
        self = super().__new__(cls, (when, had_time))
        self.note = note
        return self

    @property
    def when(self) -> datetime:
        return self[0]

    @property
    def had_time(self) -> bool:
        return self[1]


FESTIVAL_NOTE = "festival date, check"


# ---------------------------------------------------------------- spelling helpers

def _normalise(text: str) -> str:
    """Lower-case, fold spacing and commas, drop the Devanagari nukta (हफ़्ते == हफ्ते)."""
    low = unicodedata.normalize("NFC", text).lower().replace("़", "")
    low = low.replace(",", " ").replace("_", " ")
    low = re.sub(r"[.!?]+$", "", low)
    low = re.sub(r"(?<!\S)at(?!\S)", " ", low)
    return re.sub(r"\s+", " ", low).strip()


def _spellings(word: str) -> set[str]:
    """Romanised Hindi and Telugu is spelt many ways: vaaram/varam, somvar/somwar,
    shanivaram/sanivaram. Each long "aa" may be short, v may be w, sh may be s."""
    pieces = word.split("aa")
    forms: set[str] = set()
    for fill in product(("aa", "a"), repeat=len(pieces) - 1):
        out = pieces[0]
        for joiner, piece in zip(fill, pieces[1:]):
            out += joiner + piece
        forms.add(out)
    for form in list(forms):
        forms.add(form.replace("v", "w"))
        if "sh" in form:
            forms.add(form.replace("sh", "s"))
            forms.add(form.replace("sh", "s").replace("v", "w"))
    return forms


def _expand(mapping: dict[str, _T]) -> dict[str, _T]:
    """Add the spelling variants of every romanised key; script keys stay as typed."""
    out: dict[str, _T] = {}
    for key, value in mapping.items():
        key = _normalise(key)
        if key.isascii():
            for form in _spellings(key):
                out[form] = value
    for key, value in mapping.items():
        out[_normalise(key)] = value
    return out


def _expand_set(words: set[str]) -> set[str]:
    return set(_expand(dict.fromkeys(words, True)))


def _word_pattern(words) -> re.Pattern[str]:
    """Whole-word match that also works for Telugu and Devanagari, where \\b is unreliable."""
    alts = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<!\S)(?:{alts})(?!\S)")


def _squeeze(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _drop(text: str, pattern: re.Pattern[str]) -> str:
    return _squeeze(pattern.sub(" ", text))


# ---------------------------------------------------------------- word lists

_DAY_WORDS = _expand({
    # English
    "today": 0, "tonight": 0, "tomorrow": 1, "tmrw": 1, "yesterday": -1,
    "day after tomorrow": 2, "dayaftertomorrow": 2, "overmorrow": 2,
    # Telugu (romanised and script)
    "ivaala": 0, "ivvaala": 0, "ee roju": 0, "eeroju": 0, "ee rojuu": 0, "nedu": 0,
    "repu": 1, "reepu": 1, "ellundi": 2, "yellundi": 2, "ninna": -1, "monna": -2,
    "ఈరోజు": 0, "ఈ రోజు": 0, "ఇవాళ": 0, "నేడు": 0, "రేపు": 1, "ఎల్లుండి": 2, "నిన్న": -1, "మొన్న": -2,
    # Hindi (romanised and script). "kal" is ambiguous in Hindi and is left to the caller.
    "aaj": 0, "parso": 2, "parson": 2, "narso": 3, "narson": 3,
    "आज": 0, "परसों": 2, "नरसों": 3,
})

_WEEKDAYS = _expand({
    "monday": 0, "mon": 0, "somavaaram": 0, "somvaar": 0, "सोमवार": 0, "సోమవారం": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "mangalavaaram": 1, "mangalvaar": 1, "मंगलवार": 1, "మంగళవారం": 1,
    "wednesday": 2, "wed": 2, "budhavaaram": 2, "budhvaar": 2, "बुधवार": 2, "బుధవారం": 2,
    "thursday": 3, "thu": 3, "thurs": 3, "guruvaaram": 3, "guruvaar": 3, "brihaspativaar": 3,
    "brahaspativaar": 3, "गुरुवार": 3, "बृहस्पतिवार": 3, "గురువారం": 3,
    "friday": 4, "fri": 4, "shukravaaram": 4, "shukravaar": 4, "शुक्रवार": 4, "శుక్రవారం": 4,
    "saturday": 5, "sat": 5, "shanivaaram": 5, "shanivaar": 5, "शनिवार": 5, "శనివారం": 5,
    "sunday": 6, "sun": 6, "aadivaaram": 6, "ravivaar": 6, "itvaar": 6, "रविवार": 6, "इतवार": 6, "ఆదివారం": 6,
})

# Hour a part-of-day word stands for when no clock time is given.
_PARTS_OF_DAY = _expand({
    "morning": 9, "udayam": 9, "udayaniki": 9, "podduna": 9, "poddunna": 9, "poddunne": 9, "poddunaki": 9,
    "subah": 9, "subha": 9, "savere": 9, "सुबह": 9, "सवेरे": 9, "ఉదయం": 9, "పొద్దున": 9, "పొద్దున్న": 9,
    "noon": 12,
    "afternoon": 13, "madhyaahnam": 13, "madhyaanam": 13, "madhyahnaniki": 13,
    "dopahar": 13, "dopaher": 13, "dupahar": 13, "दोपहर": 13, "మధ్యాహ్నం": 13,
    "evening": 18, "saayantram": 18, "saayamtram": 18, "sayankalam": 18, "saayantraniki": 18,
    "shaam": 18, "शाम": 18, "సాయంత్రం": 18,
    "night": 20, "tonight": 20, "raatri": 20, "raathri": 20, "raatriki": 20, "raat": 20,
    "रात": 20, "रात्रि": 20, "రాత్రి": 20,
})

# Words that attach a time to a day but never change it: "repu ki", "somvaar ko", "Diwali se pehle".
_POSTPOSITIONS = _expand_set({
    "ki", "ku", "ko", "ke", "ka", "se", "lo", "loga", "lopu", "lopala", "tak", "mein", "me", "mai", "main",
    "par", "pe", "varaku", "daaka", "on", "the", "by", "before", "until", "till", "upto",
    "pehle", "pahle", "pehley", "pahile", "mundu", "munde", "mundhu", "kante", "kanna",
    "के", "की", "को", "का", "में", "से", "तक", "पहले", "पर", "కి", "కు", "లో", "లోపు", "లోగా", "ముందు", "కంటే", "వరకు",
})
_POSTPOSITIONS_RE = _word_pattern(_POSTPOSITIONS)

# "this", "next" and the like: dropped before a bare day or weekday is looked up.
_QUALIFIERS_RE = _word_pattern(_expand_set({
    "next", "this", "coming", "agle", "agla", "agli", "aane wale", "aanewale", "is", "iss",
    "vachche", "vache", "vacche", "vachhe", "vochche", "ravanunna", "अगले", "अगला", "इस", "आने वाले", "వచ్చే",
}))

# "before X": the day before. "Sankranti ki mundu", "Diwali se pehle", "before Sunday". ("lopu",
# "tak", "by" are deadlines, not shifts: "repu lopu" is tomorrow itself.)
_BEFORE_START = re.compile(r"^before\s")
_BEFORE_END = re.compile(
    r"\s(?:(?:ki|ke|se|kante|kanna|కి|కు|కంటే|के|से)\s+)?(?:mundu|munde|mundhu|pehle|pahle|pehley|pahile|before"
    r"|ముందు|पहले)(?:\s+(?:roju|rojuna|din|రోజు|दिन))?$")
# "after X": English at the start, Hindi and Telugu at the end. Shifts the day by one.
_AFTER_START = re.compile(r"^after\s")
_AFTER_END = re.compile(
    r"\s(?:ke\s+)?(?:baad|bad|baadh|tarvata|tarvatha|taruvata|taruvatha|tharvatha|tharuvatha|tarwata"
    r"|बाद|తర్వాత|తరువాత)(?:\s+(?:mein|me))?$")


def _phrases(words: set[str]) -> set[str]:
    """Period phrases are compared after postpositions are dropped, so store them that way."""
    return {_drop(w, _POSTPOSITIONS_RE) for w in _expand_set(words)}


_NEXT_WEEK = _phrases({
    "next week", "coming week", "agla hafta", "agle hafte", "agle saptah", "agle week", "aane wale hafte",
    "अगले हफ़्ते", "अगला हफ़्ता", "अगले सप्ताह",
    "vachche vaaram", "vache vaaram", "vacche vaaram", "vachhe vaaram", "vochche vaaram", "next vaaram", "వచ్చే వారం",
})
_THIS_WEEK = _phrases({
    "this week", "is hafte", "iss hafte", "is week", "is saptah", "इस हफ़्ते", "इस सप्ताह",
    "ee vaaram", "ee week", "ఈ వారం",
})
_WEEKEND = _phrases({
    "weekend", "week end", "this weekend", "is weekend", "ee weekend",
    "hafte ke ant", "hafte ke aakhir", "hafte ke akhir", "hafte ke end", "हफ़्ते के अंत", "हफ़्ते के आख़िर", "सप्ताहांत",
    "vaaram chivara", "vaaram chivari", "vaaram chivarlo", "vaaram chivaralo", "vaaraantham", "వారం చివర", "వారాంతం",
})
_NEXT_WEEKEND = _phrases({
    "next weekend", "agle weekend", "agle hafte ke ant", "agle hafte ke aakhir", "अगले हफ़्ते के अंत",
    "vachche vaaram chivara", "vachche weekend", "వచ్చే వారం చివర",
})
_NEXT_MONTH = _phrases({
    "next month", "coming month", "agle mahine", "agla mahina", "agle maheene", "agle month", "अगले महीने", "अगला महीना",
    "vachche nela", "vache nela", "vacche nela", "vachhe nela", "vochche nela", "vachche nelalo", "next nela", "వచ్చే నెల",
})
_MONTH_END = _phrases({
    "end of month", "end of the month", "end of this month", "month end", "monthend", "this month", "by month end",
    "is mahine ke ant tak", "is mahine ke ant", "mahine ke ant", "mahine ke ant tak", "mahine ke aakhir",
    "mahine ke aakhir tak", "mahine ke aakhri", "mahine ke akhir", "mahine ke last", "mahine ke end", "is mahine",
    "is month", "month ke end", "महीने के अंत", "इस महीने के अंत तक", "महीने के आख़िर", "इस महीने",
    "ee nela chivara", "nela chivara", "nela chivari", "nela chivarlo", "nela chivariki", "nelaakhari", "nelaakharu",
    "nelaakhariki", "nela aakhari", "nela aakharu", "ee nela", "ee month", "ఈ నెల చివర", "నెల చివర", "నెలాఖరి", "నెలాఖరు", "ఈ నెల",
})

# ---------------------------------------------------------------- festivals

# Lunar dates are India observances for 2026 and 2027, checked on 2026-11-09 against:
#   Ugadi      https://www.officeholidays.com/holidays/india/ugadi , https://hindutone.com/festivals/ugadi-2027/
#              (a few sites say 20 Mar 2026 / 8 Apr 2027; the majority and Drik Panchang say 19 Mar / 7 Apr)
#   Holi       https://www.indiatvnews.com/lifestyle/news/holi-date-2026-rangwali-holi-2026-date-holika-dahan-2026-holi-kab-hai-2026-02-26-1031733
#              https://www.drikpanchang.com/festivals/holi/festivals-holi-rangwali.html?year=2027 (Rangwali Holi, not Holika Dahan;
#              publicholidays.com lists 23 Mar 2027, the panchang sources agree on 22 Mar)
#   Eid        https://www.freepressjournal.in/lifestyle/when-is-eid-2026-moon-sighting-in-india-march-18-or-19-know-correct-eid-ul-fitr-date
#              (moon not seen on 20 Mar 2026, Eid on 21 Mar); 2027 is a forecast, 9 to 11 Mar depending on sighting,
#              https://www.officeholidays.com/countries/india/idul_fitr.php and https://www.calendarlabs.com/holidays/india/eid-ul-fitr.php say 10 Mar
#   Ganesh     https://www.drikpanchang.com/festivals/ganesh-chaturthi/ganesh-chaturthi-date-time.html?year=2026 ,
#              https://dekhopanchang.com/en/festivals/ganesh-chaturthi/2027 (a few sites say 15 Sep 2026)
#   Dasara     https://www.drikpanchang.com/festivals/vijayadashami/vijayadashami-date-time.html?year=2027 ,
#              https://dekhopanchang.com/en/festivals/dussehra (universaltimedate.com says 10 Oct 2027)
#   Diwali     https://www.drikpanchang.com/ via https://hindutone.com/festivals/diwali-2026-date-lakshmi-puja-muhurat/ ,
#              https://en.wikipedia.org/wiki/Diwali (29 Oct 2027)
#   Sankranti  https://www.drikpanchang.com/sankranti/sankranti.html?year=2027 : the Sun enters Makara at 21:14 on 14 Jan 2027,
#              so Indian panchangs keep the festival on 15 Jan; general calendars print 14 Jan. 14 Jan is used for other years.
FESTIVALS: dict[str, dict[int, date]] = {
    "sankranti": {2026: date(2026, 1, 14), 2027: date(2027, 1, 15)},
    "republic_day": {2026: date(2026, 1, 26), 2027: date(2027, 1, 26)},
    "ugadi": {2026: date(2026, 3, 19), 2027: date(2027, 4, 7)},
    "holi": {2026: date(2026, 3, 4), 2027: date(2027, 3, 22)},
    "eid": {2026: date(2026, 3, 21), 2027: date(2027, 3, 10)},
    "independence_day": {2026: date(2026, 8, 15), 2027: date(2027, 8, 15)},
    "ganesh_chaturthi": {2026: date(2026, 9, 14), 2027: date(2027, 9, 4)},
    "dasara": {2026: date(2026, 10, 20), 2027: date(2027, 10, 9)},
    "diwali": {2026: date(2026, 11, 8), 2027: date(2027, 10, 29)},
    "christmas": {2026: date(2026, 12, 25), 2027: date(2027, 12, 25)},
}
# Same day every year; used for years the table does not cover.
_FIXED_FESTIVALS = {"sankranti": (1, 14), "republic_day": (1, 26), "independence_day": (8, 15), "christmas": (12, 25)}

_FESTIVAL_NAMES = {
    "sankranti": "Sankranti", "republic_day": "Republic Day", "ugadi": "Ugadi", "holi": "Holi", "eid": "Eid",
    "independence_day": "Independence Day", "ganesh_chaturthi": "Ganesh Chaturthi", "dasara": "Dasara",
    "diwali": "Diwali", "christmas": "Christmas",
}

_FESTIVAL_WORDS = _expand({
    "sankranti": "sankranti", "sankraanti": "sankranti", "makar sankranti": "sankranti", "makara sankranti": "sankranti",
    "pongal": "sankranti", "uttarayan": "sankranti", "సంక్రాంతి": "sankranti", "మకర సంక్రాంతి": "sankranti",
    "పొంగల్": "sankranti", "संक्रांति": "sankranti", "मकर संक्रांति": "sankranti", "पोंगल": "sankranti", "उत्तरायण": "sankranti",
    "republic day": "republic_day", "gantantra diwas": "republic_day", "gantantra divas": "republic_day",
    "गणतंत्र दिवस": "republic_day", "రిపబ్లిక్ డే": "republic_day",
    "ugaadi": "ugadi", "yugaadi": "ugadi", "gudi padwa": "ugadi", "gudi padva": "ugadi", "gudipadwa": "ugadi",
    "ఉగాది": "ugadi", "उगादी": "ugadi", "युगादि": "ugadi", "गुड़ी पड़वा": "ugadi",
    "holi": "holi", "rangwali holi": "holi", "dhulandi": "holi", "dhuleti": "holi", "होली": "holi", "హోళీ": "holi", "హోలీ": "holi",
    "eid": "eid", "eid al fitr": "eid", "eid ul fitr": "eid", "eid-ul-fitr": "eid", "eid-al-fitr": "eid", "eid ul-fitr": "eid",
    "eid al-fitr": "eid", "id-ul-fitr": "eid", "eidulfitr": "eid", "ramzan": "eid", "ramjan": "eid", "ramadan": "eid",
    "ramzaan": "eid", "ramzan eid": "eid", "ramjan eid": "eid", "ramzan id": "eid", "meethi eid": "eid", "chhoti eid": "eid",
    "ईद": "eid", "ईद उल फितर": "eid", "ईद-उल-फितर": "eid", "रमज़ान": "eid", "रमज़ान ईद": "eid", "రంజాన్": "eid", "రమజాన్": "eid", "ఈద్": "eid",
    "independence day": "independence_day", "swatantrata diwas": "independence_day", "swatantrata divas": "independence_day",
    "swatantra diwas": "independence_day", "स्वतंत्रता दिवस": "independence_day", "स्वतन्त्रता दिवस": "independence_day",
    "स्वाधीनता दिवस": "independence_day", "స్వాతంత్ర్య దినోత్సవం": "independence_day",
    "ganesh chaturthi": "ganesh_chaturthi", "ganesh chaturti": "ganesh_chaturthi", "ganesh chathurthi": "ganesh_chaturthi",
    "ganesh chavithi": "ganesh_chaturthi", "vinayaka chavithi": "ganesh_chaturthi", "vinayaka chaviti": "ganesh_chaturthi",
    "vinayaka chaturthi": "ganesh_chaturthi", "vinayaka chaturdhi": "ganesh_chaturthi", "vinayaka chauthi": "ganesh_chaturthi",
    "ganpati": "ganesh_chaturthi", "ganapati": "ganesh_chaturthi", "ganesh utsav": "ganesh_chaturthi",
    "ganeshotsav": "ganesh_chaturthi", "ganpati festival": "ganesh_chaturthi", "ganesh festival": "ganesh_chaturthi",
    "गणेश चतुर्थी": "ganesh_chaturthi", "गणपति": "ganesh_chaturthi", "विनायक चतुर्थी": "ganesh_chaturthi",
    "వినాయక చవితి": "ganesh_chaturthi", "వినాయక చతుర్థి": "ganesh_chaturthi", "గణేష్ చతుర్థి": "ganesh_chaturthi",
    "dasara": "dasara", "dassera": "dasara", "dussehra": "dasara", "dusshera": "dasara", "dashera": "dasara",
    "dashehra": "dasara", "dussera": "dasara", "vijayadashami": "dasara", "vijaya dashami": "dasara",
    "vijayadashmi": "dasara", "दशहरा": "dasara", "विजयादशमी": "dasara", "विजयदशमी": "dasara", "दसरा": "dasara",
    "దసరా": "dasara", "విజయదశమి": "dasara",
    "diwali": "diwali", "divali": "diwali", "deepavali": "diwali", "dipavali": "diwali", "deepaavali": "diwali",
    "deewali": "diwali", "diwaali": "diwali", "दिवाली": "diwali", "दीवाली": "diwali", "दीपावली": "diwali", "दिपावली": "diwali",
    "దీపావళి": "diwali", "దివాళీ": "diwali",
    "christmas": "christmas", "xmas": "christmas", "x mas": "christmas", "bada din": "christmas", "bade din": "christmas",
    "क्रिसमस": "christmas", "बड़ा दिन": "christmas", "క్రిస్మస్": "christmas", "క్రిస్టమస్": "christmas",
})
_FESTIVAL_RE = _word_pattern(_FESTIVAL_WORDS)

# Words that may surround a festival name without changing the day: "Diwali ke din", "Diwali roju".
_FESTIVAL_FILLERS_RE = _word_pattern(_expand_set({
    "din", "wale", "vale", "roju", "rojuna", "nadu", "naadu", "naati", "day", "festival", "pandaga", "panduga", "pandga",
    "tyohar", "tyohaar", "tyauhar", "samay", "time", "दिन", "वाले", "त्योहार", "त्यौहार", "రోజు", "నాడు", "పండుగ",
}))

# ---------------------------------------------------------------- patterns

_REL = re.compile(r"^(?:\+|in\s+)(\d+)\s*(m|min|mins|minutes?|h|hr|hrs|hours?|d|days?|w|weeks?)$")
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|bajey|gantalaku|gantaku|gantala|ganta|o'clock|oclock)?\b")
_ISOISH = re.compile(r"^\d{4}-\d{2}-\d{2}")
_YEAR = re.compile(r"(?<!\S)(20\d{2})(?!\S)")
# "12 tarikh", "12 va tedi", "12 तारीख": a day of the month by number.
_DATE_NUM = re.compile(
    r"^(\d{1,2})\s*(?:va|th|st|nd|rd)?\s*(?:taarikh|tarikh|tareekh|tareek|tarik|tedi|tedhi|tareeku|तारीख|तारीक|తేదీ|తేది)$")
_PART_RE = _word_pattern(_PARTS_OF_DAY)
_DAY_RE = _word_pattern(_DAY_WORDS)


# ---------------------------------------------------------------- pieces

def _clock(m: re.Match[str], part_hour: int | None) -> time:
    """A matched "6pm", "18:30", "6 baje"; with a part-of-day word "shaam 6 baje" means 18:00."""
    h, minute, marker = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if marker == "pm" and h < 12:
        h += 12
    elif marker == "am" and h == 12:
        h = 0
    elif marker not in ("am", "pm") and part_hour is not None and part_hour >= 12 and h < 12:
        h += 12
    if h > 23 or minute > 59:
        raise WhenError(f"'{m.group(0).strip()}' is not a valid time")
    return time(h, minute)


def _extract_time(text: str) -> tuple[time | None, str]:
    """Pull an explicit clock time or a part-of-day word out of the text."""
    part = _PART_RE.search(text)
    if part:
        hour = _PARTS_OF_DAY[part.group(0)]
        rest = _squeeze(text[: part.start()] + " " + text[part.end():])
        m = _TIME.search(rest)
        if m and (m.group(2) or m.group(3)):
            return _clock(m, hour), _squeeze(rest[: m.start()] + " " + rest[m.end():])
        return time(hour, 0), rest
    m = _TIME.search(text)
    if m and (m.group(2) or m.group(3)):
        return _clock(m, None), _squeeze(text[: m.start()] + " " + text[m.end():])
    return None, text


def _strip_relations(rest: str) -> tuple[str, int]:
    """Drop postpositions and "before"; "after X" is noted as a one-day shift."""
    shift = 0
    if _AFTER_START.match(rest):
        rest, shift = _AFTER_START.sub("", rest), 1
    elif _AFTER_END.search(rest):
        rest, shift = _AFTER_END.sub("", rest), 1
    elif _BEFORE_START.match(rest):
        rest, shift = _BEFORE_START.sub("", rest), -1
    elif _BEFORE_END.search(rest):
        rest, shift = _BEFORE_END.sub("", rest), -1
    return _drop(rest, _POSTPOSITIONS_RE), shift


def _period_day(rest: str, now: datetime) -> date | None:
    """Next week, this week, the weekend, next month, the end of the month; optionally
    with a weekday: "agle hafte somvaar" is the Monday of next week."""
    today = now.date()
    monday = today - timedelta(days=today.weekday())
    words = rest.split(" ")
    weekday: int | None = None
    core = rest
    if len(words) > 1 and words[-1] in _WEEKDAYS:
        weekday, core = _WEEKDAYS[words[-1]], " ".join(words[:-1])
    elif len(words) > 1 and words[0] in _WEEKDAYS:
        weekday, core = _WEEKDAYS[words[0]], " ".join(words[1:])
    if core in _NEXT_WEEK:
        return monday + timedelta(days=7 + (weekday or 0))
    if core in _THIS_WEEK:
        if weekday is None:
            return monday + timedelta(days=6)
        day = monday + timedelta(days=weekday)
        return day if day >= today else day + timedelta(days=7)
    if weekday is not None:
        return None
    if core in _NEXT_WEEKEND:
        return monday + timedelta(days=12)
    if core in _WEEKEND:
        return today if today.weekday() == 6 else monday + timedelta(days=5)
    if core in _NEXT_MONTH:
        return (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    if core in _MONTH_END:
        return today.replace(day=calendar.monthrange(today.year, today.month)[1])
    return None


def _festival_date(key: str, year: int | None, today: date) -> date:
    table, fixed = FESTIVALS[key], _FIXED_FESTIVALS.get(key)
    name = _FESTIVAL_NAMES[key]
    if year is not None:
        if year in table:
            return table[year]
        if fixed:
            return date(year, *fixed)
        raise WhenError(f"I do not have the {name} date for {year}; give the date instead")
    for y in (today.year, today.year + 1):
        day = table.get(y) or (date(y, *fixed) if fixed else None)
        if day is not None and day >= today:
            return day
    raise WhenError(f"I do not have the {name} date after {max(table)}; give the date instead")


def upcoming_festivals(today: date, days: int = 120) -> list[tuple[str, date]]:
    """(name, date) of every festival in the table within `days` of today, soonest first. For the
    context, so the assistant knows the dates without a web lookup."""
    out: list[tuple[str, date]] = []
    for key in FESTIVALS:
        try:
            day = _festival_date(key, None, today)
        except WhenError:
            continue
        if (day - today).days <= days:
            out.append((_FESTIVAL_NAMES[key], day))
    return sorted(out, key=lambda x: x[1])


def _festival_day(rest: str, now: datetime) -> tuple[date | None, str | None]:
    """"Diwali", "Diwali ke din", "Deepavali 2027": the next occurrence from now."""
    m = _FESTIVAL_RE.search(rest)
    if not m:
        return None, None
    remainder = _squeeze(rest[: m.start()] + " " + rest[m.end():])
    year = None
    ym = _YEAR.search(remainder)
    if ym:
        year = int(ym.group(1))
        remainder = _squeeze(remainder[: ym.start()] + " " + remainder[ym.end():])
    if _drop(remainder, _FESTIVAL_FILLERS_RE):
        return None, None
    return _festival_date(_FESTIVAL_WORDS[m.group(0)], year, now.date()), FESTIVAL_NOTE


def _numbered_day(rest: str, today: date) -> date | None:
    """"12 tarikh" or "12 tedi": that day of this month, or of the next if it has passed."""
    m = _DATE_NUM.match(rest)
    if not m:
        return None
    wanted = int(m.group(1))
    if not 1 <= wanted <= 31:
        raise WhenError(f"there is no day {wanted} in a month")
    first = today.replace(day=1)
    for _ in range(3):
        if wanted <= calendar.monthrange(first.year, first.month)[1]:
            day = first.replace(day=wanted)
            if day >= today:
                return day
        first = (first + timedelta(days=32)).replace(day=1)
    raise WhenError(f"could not place day {wanted}")


def _plain_day(rest: str, clock: time | None, now: datetime, raw: str) -> date:
    """A day word, a weekday, a bare clock time, or whatever dateutil can read."""
    rest = _drop(rest, _QUALIFIERS_RE)
    if rest in _DAY_WORDS:
        return (now + timedelta(days=_DAY_WORDS[rest])).date()
    if rest in _WEEKDAYS:
        ahead = (_WEEKDAYS[rest] - now.weekday()) % 7
        return (now + timedelta(days=ahead or 7)).date()
    numbered = _numbered_day(rest, now.date())
    if numbered is not None:
        return numbered
    if rest == "" and clock is not None:
        day = now.date()
        if datetime.combine(day, clock, now.tzinfo) <= now:
            day = day + timedelta(days=1)
        return day
    if rest:
        m = _DAY_RE.search(rest)
        if m:
            return (now + timedelta(days=_DAY_WORDS[m.group(0)])).date()
        try:
            parsed = dateparser.parse(rest, default=datetime(now.year, now.month, now.day), dayfirst=True)
            day = parsed.date()
            if day < now.date() and str(now.year) not in rest:
                day = day.replace(year=day.year + 1)
            return day
        except (ValueError, OverflowError) as e:
            raise WhenError(
                f"could not understand the time '{raw}'. Use words like today, tomorrow, "
                "sunday, +3d, or a date like 2026-11-07 18:00"
            ) from e
    raise WhenError(f"could not understand the time '{raw}'")


# ---------------------------------------------------------------- public

def parse_when(text: str, now: datetime, default_hour: int = 9) -> When:
    """Returns (aware datetime in now's timezone, whether a clock time was given); the pair
    also carries `.note`, set to "festival date, check" when a festival name fixed the day.

    Accepts ISO dates and datetimes, relative offsets ("+3d", "in 2 hours"), day words in
    English, Telugu and Hindi, weekday names, parts of the day ("repu sayantram", "kal
    shaam 6 baje"), periods ("agle hafte", "nelaakhari", "end of month") and festival names
    ("Diwali se pehle"). A bare day gets `default_hour`. "kal" is left to the caller.
    """
    tz = now.tzinfo or ZoneInfo("Asia/Kolkata")
    raw = (text or "").strip()
    if not raw:
        raise WhenError("no time given")
    low = _normalise(raw)

    if _ISOISH.match(low):
        try:
            dt = dateparser.isoparse(raw.replace(" ", "T", 1) if "T" not in raw and len(raw) > 10 else raw)
        except ValueError as e:
            raise WhenError(f"could not read '{raw}' as a date") from e
        had_time = len(raw) > 10
        if not had_time:
            dt = datetime.combine(dt.date(), time(default_hour, 0))
        return When(dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz), had_time)

    m = _REL.match(low)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0]
        if unit == "m":
            return When(now + timedelta(minutes=n), True)
        if unit == "h":
            return When(now + timedelta(hours=n), True)
        days = n * 7 if unit == "w" else n
        return When(datetime.combine((now + timedelta(days=days)).date(), time(default_hour, 0), tz), False)

    clock, rest = _extract_time(low)
    rest, shift = _strip_relations(rest)
    note = None
    day = _period_day(rest, now)
    if day is None:
        day, note = _festival_day(rest, now)
    if day is None:
        day = _plain_day(rest, clock, now, raw)
    if shift and rest:
        day += timedelta(days=shift)
    return When(datetime.combine(day, clock or time(default_hour, 0), tz), clock is not None, note)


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
