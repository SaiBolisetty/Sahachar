"""Small shared helpers: JSON shaping, short ids, money, and script-insensitive text matching."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any, Iterable
from uuid import UUID

# ---------------------------------------------------------------------------
# JSON shaping
# ---------------------------------------------------------------------------


def jsonable(value: Any) -> Any:
    """Turn database values into plain JSON types."""
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, Decimal):
        f = float(value)
        return int(f) if f == int(f) else round(f, 3)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, UUID) or type(value).__name__ == "UUID":
        return str(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    if hasattr(value, "items"):  # asyncpg.Record
        return {str(k): jsonable(v) for k, v in value.items()}
    return str(value)


def sid(value: Any) -> str:
    """Short id shown to models and people: the first 8 hex characters of a uuid."""
    return str(value)[:8]


_HEX8 = re.compile(r"^[0-9a-f]{8}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def looks_like_id(text: str) -> bool:
    t = text.strip().lower().strip("[]")
    return bool(_HEX8.match(t) or _UUID.match(t))


def clean_id(text: str) -> str:
    return text.strip().lower().strip("[]")


def inr(amount: Any) -> str:
    """Rs 1,20,000 style is common in India, but plain thousands separators read fine everywhere."""
    d = Decimal(str(amount or 0))
    if d == d.to_integral_value():
        return f"₹{int(d):,}"
    return f"₹{d:,.2f}"


def qty_str(q: Any) -> str:
    d = Decimal(str(q))
    return str(int(d)) if d == d.to_integral_value() else f"{d.normalize()}"


# ---------------------------------------------------------------------------
# Script-insensitive folding
#
# Speech-to-text returns Telugu or Devanagari script; names are usually stored in Latin
# letters. Indic Unicode blocks share one layout (ISCII), so one table keyed by the offset
# inside the block romanises all of them. The result is deliberately lossy: it exists only
# so that "సునీత", "Sunitha" and "sunita" fold to the same string.
# ---------------------------------------------------------------------------

_INDIC_BASES = (0x0900, 0x0980, 0x0A00, 0x0A80, 0x0B00, 0x0B80, 0x0C00, 0x0C80, 0x0D00)

_VOWELS = {
    0x05: "a", 0x06: "a", 0x07: "i", 0x08: "i", 0x09: "u", 0x0A: "u", 0x0B: "ru",
    0x0D: "e", 0x0E: "e", 0x0F: "e", 0x10: "ai", 0x11: "o", 0x12: "o", 0x13: "o", 0x14: "au",
}
_MATRAS = {
    0x3E: "a", 0x3F: "i", 0x40: "i", 0x41: "u", 0x42: "u", 0x43: "ru",
    0x45: "e", 0x46: "e", 0x47: "e", 0x48: "ai", 0x49: "o", 0x4A: "o", 0x4B: "o", 0x4C: "au",
}
_CONSONANTS = {
    0x15: "k", 0x16: "k", 0x17: "g", 0x18: "g", 0x19: "n",
    0x1A: "ch", 0x1B: "ch", 0x1C: "j", 0x1D: "j", 0x1E: "n",
    0x1F: "t", 0x20: "t", 0x21: "d", 0x22: "d", 0x23: "n",
    0x24: "t", 0x25: "t", 0x26: "d", 0x27: "d", 0x28: "n",
    0x2A: "p", 0x2B: "p", 0x2C: "b", 0x2D: "b", 0x2E: "m",
    0x2F: "y", 0x30: "r", 0x31: "r", 0x32: "l", 0x33: "l", 0x34: "l",
    0x35: "v", 0x36: "s", 0x37: "s", 0x38: "s", 0x39: "h",
}
_SIGNS = {0x01: "n", 0x02: "n", 0x03: "h"}
_VIRAMA = 0x4D
# Scripts whose final inherent vowel is written but not said: रमेश is Ramesh, not Ramesha.
# Telugu and the other southern scripts say it, and spell a bare final consonant with a virama.
_SILENT_FINAL_A = (0x0900, 0x0980, 0x0A00, 0x0A80)  # Devanagari, Bengali, Gurmukhi, Gujarati


def _indic_offset(ch: str) -> int | None:
    cp = ord(ch)
    for base in _INDIC_BASES:
        if base <= cp < base + 0x80:
            return cp - base
    return None


def romanise(text: str) -> str:
    out: list[str] = []
    pending_a = False  # a consonant's inherent vowel, emitted unless a matra or virama follows
    silent_at_end = False  # or unless the word ends here in a script that drops the final one
    for ch in text:
        off = _indic_offset(ch)
        if off is None:
            if pending_a and not silent_at_end:
                out.append("a")
            pending_a = False
            out.append(ch)
            continue
        silent_at_end = ord(ch) - off in _SILENT_FINAL_A
        if off in _CONSONANTS:
            if pending_a:
                out.append("a")
            out.append(_CONSONANTS[off])
            pending_a = True
        elif off in _MATRAS:
            out.append(_MATRAS[off])
            pending_a = False
        elif off == _VIRAMA:
            pending_a = False
        elif off in _VOWELS:
            if pending_a:
                out.append("a")
                pending_a = False
            out.append(_VOWELS[off])
        elif off in _SIGNS:
            if pending_a:
                out.append("a")
                pending_a = False
            out.append(_SIGNS[off])
        elif 0x66 <= off <= 0x6F:
            if pending_a:
                out.append("a")
                pending_a = False
            out.append(str(off - 0x66))
        # anything else (nukta, rare signs) is dropped
    if pending_a and not silent_at_end:
        out.append("a")
    return "".join(out)


_NON_WORD = re.compile(r"[^a-z0-9#]+")
_REPEAT = re.compile(r"(.)\1+")
# Spellings that sound alike in Indian names and places, in the order they are applied.
# "ai" is left alone on purpose: Sai is not Se.
_SOUNDS_ALIKE = (
    ("x", "ks"), ("z", "j"), ("q", "k"), ("f", "p"), ("ck", "k"),      # Laxmi, Zubair, Farhan
    ("au", "o"), ("ou", "o"), ("ow", "o"),                               # Gauri, Gouri, Gowri; before w becomes v
    ("th", "t"), ("dh", "d"), ("bh", "b"), ("kh", "k"), ("gh", "g"), ("ph", "p"), ("sh", "s"),
    ("w", "v"), ("ee", "i"), ("oo", "u"), ("y", "i"),
)


_SOFT_C = re.compile(r"c(?=[eiy])")


def fold(text: str) -> str:
    """Lower-case, romanise, and flatten spelling variation into one rough phonetic key, so that
    Sunitha, Sunita and సునీత fold alike, as do Lakshmi and Laxmi. For matching only, never display."""
    t = romanise(text or "").lower()
    t = _NON_WORD.sub(" ", t)
    words = []
    for w in t.split():
        if "c" in w:
            w = w.replace("ch", "\x01")                      # keep ch; then c is s before e, i, y and k elsewhere
            w = _SOFT_C.sub("s", w).replace("c", "k").replace("\x01", "ch")
        for spelling, sound in _SOUNDS_ALIKE:
            w = w.replace(spelling, sound)
        w = _REPEAT.sub(r"\1", w)
        if len(w) > 4 and w.endswith("u"):              # Rameshu, Ramesu: Telugu's vowel on a borrowed name
            w = w[:-1]
        if len(w) > 1 and w.endswith("h") and w[-2] not in "aeiou":
            w = w[:-1]
        words.append(w)
    return " ".join(words)


# Case and postposition suffixes that glue onto names in Telugu and Hindi speech, and the
# honorifics and kin words said right after a name: "Sunithaki" (to Sunitha), "Saito" (with
# Sai), "Ravigaru", "Sai se", "Rameshbhai", "Raviji". Compared against folded tokens, so they are
# kept folded, and also without a final u, which fold drops from a longer word ("ravigaru").
_SUFFIX_WORDS = (
    # Telugu
    "ki", "ku", "ni", "nu", "to", "tho", "lo", "di", "ti", "kosam", "nunchi", "nundi", "valla", "daggara",
    "garu", "gaaru", "gari", "gariki", "gaadu", "akka", "anna", "amma",
    # Hindi
    "ko", "ka", "ke", "se", "ne", "me", "mein", "pe", "par", "wala", "wali", "wale",
    "ji", "sahab", "saab", "bhai", "bhaiya", "behen", "didi",
)
_SUFFIXES = frozenset(form for word in _SUFFIX_WORDS for form in (fold(word), fold(word).rstrip("u")))


_VOWELS_RE = re.compile(r"[aeiouy]")


def skeleton(word: str) -> str:
    """A folded word without its vowels: what survives when a recogniser writes an English word the
    way it is said in Telugu or Hindi (ట్రేడర్స్ "tredars" and "traders" are both "trdrs")."""
    return _VOWELS_RE.sub("", word)


def _word_score(alias: str, token: str) -> float:
    if alias == token:
        return 1.0
    if len(alias) >= 3 and token.startswith(alias) and token[len(alias):] in _SUFFIXES:
        return 0.95
    if len(alias) >= 4 and token.startswith(alias) and len(token) - len(alias) <= 3:
        return 0.85
    if len(alias) >= 4 and len(token) >= 4:
        r = SequenceMatcher(None, alias, token).ratio()
        if r >= 0.84:
            return r * 0.95
    return 0.0


def mention_score(alias_folded: str, utterance_tokens: list[str]) -> float:
    """How strongly a folded name or alias is mentioned in a folded, tokenised utterance."""
    if not alias_folded:
        return 0.0
    words = alias_folded.split()
    n = len(words)
    best = 0.0
    if n == 1:
        for tok in utterance_tokens:
            best = max(best, _word_score(words[0], tok))
        return best
    joined = "".join(words)
    for i in range(0, max(len(utterance_tokens) - n + 1, 0)):
        window = utterance_tokens[i : i + n]
        if window[:-1] == words[:-1]:
            best = max(best, _word_score(words[-1], window[-1]))
        best = max(best, _word_score(joined, "".join(window)) * 0.97)
    for tok in utterance_tokens:  # "sunithaakka" written as one word
        best = max(best, _word_score(joined, tok) * 0.9)
    return best


def best_mention(names: Iterable[str], utterance_tokens: list[str]) -> tuple[float, str]:
    """Best score over a node's name and aliases. A multi-word name also matches, more
    weakly, on its first word alone ("Sai" for "Sai Kumar")."""
    best, matched = 0.0, ""
    for raw in names:
        f = fold(raw)
        if not f:
            continue
        s = mention_score(f, utterance_tokens)
        if s > best:
            best, matched = s, raw
        parts = f.split()
        if len(parts) > 1 and len(parts[0]) >= 3:
            s2 = mention_score(parts[0], utterance_tokens) * 0.8
            if s2 > best:
                best, matched = s2, raw
    return best, matched


def similar(a: str, b: str) -> float:
    return SequenceMatcher(None, fold(a), fold(b)).ratio()


# ---------------------------------------------------------------------------
# Figures a person gave, however they wrote them
# ---------------------------------------------------------------------------

_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
# A figure in digits, or a run of letters in any script (Indic vowel signs are not \w, so the
# block ranges are named too). Punctuation and symbols fall between tokens.
_TOKEN = re.compile(_FIGURE.pattern + r"|(?:[^\W\d_]|[ऀ-ൿ])+")

# Number words, Telugu, Hindi and English, in Roman and in script. Each table is looked up by
# the word as written and then by its plain spelling (see _plain), so moodu, mudu and మూడు all
# land on 3. Fractions are given as strings so they become exact Decimals.
_COUNTS = {
    # Telugu
    "okati": 1, "oka": 1, "ఒకటి": 1, "ఒక": 1,
    "rendu": 2, "రెండు": 2,
    "moodu": 3, "మూడు": 3,
    "naalugu": 4, "నాలుగు": 4,
    "aidu": 5, "ayidu": 5, "ఐదు": 5,
    "aaru": 6, "ఆరు": 6,
    "edu": 7, "yedu": 7, "ఏడు": 7,
    "enimidi": 8, "yenimidi": 8, "ఎనిమిది": 8,
    "tommidi": 9, "తొమ్మిది": 9,
    "padi": 10, "పది": 10,
    "padakondu": 11, "పదకొండు": 11,
    "pannendu": 12, "పన్నెండు": 12,
    "iravai": 20, "ఇరవై": 20,
    "muppai": 30, "ముప్పై": 30,
    "nalabhai": 40, "నలభై": 40,
    "yaabhai": 50, "యాభై": 50,
    "aravai": 60, "అరవై": 60,
    "debbai": 70, "డెబ్బై": 70,
    "enabhai": 80, "ఎనభై": 80,
    "tombhai": 90, "తొంభై": 90,
    "ara": "0.5", "అర": "0.5", "sagam": "0.5", "సగం": "0.5",
    "paavu": "0.25", "పావు": "0.25",
    "mukkaalu": "0.75", "ముక్కాలు": "0.75",
    # Hindi
    "ek": 1, "एक": 1,
    "do": 2, "दो": 2,
    "teen": 3, "तीन": 3,
    "chaar": 4, "चार": 4,
    "paanch": 5, "पाँच": 5, "पांच": 5,
    "chhe": 6, "che": 6, "chhah": 6, "छह": 6, "छे": 6, "छः": 6,
    "saat": 7, "सात": 7,
    "aath": 8, "आठ": 8,
    "nau": 9, "नौ": 9,
    "das": 10, "दस": 10,
    "bees": 20, "बीस": 20,
    "tees": 30, "तीस": 30,
    "chaalis": 40, "चालीस": 40,
    "pachaas": 50, "पचास": 50,
    "saath": 60, "साठ": 60,
    "sattar": 70, "सत्तर": 70,
    "assi": 80, "अस्सी": 80,
    "nabbe": 90, "नब्बे": 90,
    "onnara": "1.5", "ఒన్నర": "1.5",          # Telugu "one and a half", irregular
    "dedh": "1.5", "डेढ़": "1.5",
    "dhai": "2.5", "ढाई": "2.5",
    "aadha": "0.5", "आधा": "0.5", "half": "0.5",
    "paav": "0.25", "पाव": "0.25",
}
# A scale multiplies the count before it. Alone, a singular scale means one of itself: "sau" is 100.
_SCALES = {
    "hundred": 100, "vanda": 100, "nooru": 100, "వంద": 100, "sau": 100, "सौ": 100,
    "thousand": 1000, "veyyi": 1000, "veyi": 1000, "వెయ్యి": 1000,
    "hazaar": 1000, "hazar": 1000, "hajaar": 1000, "hajar": 1000, "हज़ार": 1000, "हजार": 1000,
    "lakh": 100_000, "laakh": 100_000, "lac": 100_000, "लाख": 100_000, "laksha": 100_000, "లక్ష": 100_000,
    "crore": 10_000_000, "karod": 10_000_000, "करोड़": 10_000_000, "koti": 10_000_000, "కోటి": 10_000_000,
    "dozen": 12, "darjan": 12, "दर्जन": 12, "డజను": 12,
    "jodi": 2, "jodu": 2, "जोड़ी": 2, "జోడు": 2,
}
# Plural scales, and "k", mean nothing without a count: "vela" alone is a time of day, "K" an initial.
_SCALE_PLURALS = {
    "k": 1000, "thousands": 1000, "veyyilu": 1000, "velu": 1000, "vela": 1000, "వేలు": 1000, "వేల": 1000,
    "hundreds": 100, "vandalu": 100, "vandala": 100, "వందలు": 100,
    "lakhs": 100_000, "lacs": 100_000, "lakshalu": 100_000, "lakshala": 100_000, "లక్షలు": 100_000,
    "crores": 10_000_000, "kotlu": 10_000_000, "కోట్లు": 10_000_000,
}
# Fractions said before the number they shift: sava do 2.25, paune do 1.75, saadhe teen 3.5;
# before a scale they shift one of it: sava sau 125, paune sau 75. Alone, sava is 1.25.
_SHIFT_BEFORE = {"sava": "0.25", "सवा": "0.25", "paune": "-0.25", "पौने": "-0.25", "saadhe": "0.5", "साढ़े": "0.5"}
# Fractions said after the number: okati nara 1.5, rendu nara 2.5.
_SHIFT_AFTER = {"nara": "0.5", "నర": "0.5"}

_ASPIRATE = re.compile(r"(?<=[tdbkgps])h+")


def _plain(word: str) -> str:
    """One spelling for a number word: moodu, mudu and మూడు; hazaar, hajar and हज़ार; thommidi and tommidi."""
    w = romanise(word).lower().replace("ee", "i").replace("oo", "u").replace("z", "j")
    return _REPEAT.sub(r"\1", _ASPIRATE.sub("", w))


_WORDS: dict[str, tuple[str, Decimal]] = {}
for _kind, _table in (("count", _COUNTS), ("scale", _SCALES), ("plural", _SCALE_PLURALS),
                      ("before", _SHIFT_BEFORE), ("after", _SHIFT_AFTER)):
    for _word, _value in _table.items():
        _WORDS[unicodedata.normalize("NFC", _word)] = (_kind, Decimal(str(_value)))
_PLAIN_WORDS: dict[str, tuple[str, Decimal]] = {}
for _word, _entry in _WORDS.items():
    _PLAIN_WORDS.setdefault(_plain(_word), _entry)   # the first listed spelling wins a tie: saat 7, not saath 60
_NOTHING = ("", Decimal(0))


_HALF_SUFFIXES = ("nnara", "nara", "న్నర")       # rendunnara 2.5, moodunnara 3.5, okatinnara 1.5, రెండున్నర 2.5


def _lookup(token: str) -> tuple[str, Decimal]:
    """What a token says as a number: a figure in digits, a listed word in any spelling, or nothing."""
    if token[0].isdigit():
        return "count", Decimal(token.replace(",", ""))
    found = _WORDS.get(token) or _PLAIN_WORDS.get(_plain(token))
    if found:
        return found
    for suffix in _HALF_SUFFIXES:
        if token.endswith(suffix) and len(token) > len(suffix) + 2:
            stem = token[: -len(suffix)]
            for spelling in (stem, stem + "u", stem + "i", stem + "a"):
                kind, value = _WORDS.get(spelling) or _PLAIN_WORDS.get(_plain(spelling)) or _NOTHING
                if kind == "count" and value == value.to_integral_value():
                    return "count", value + Decimal("0.5")
    return _NOTHING


def number_key(value: Any) -> str:
    """One spelling for a number, so 350, 350.0 and "350.00" compare equal."""
    return format(Decimal(str(value)).normalize(), "f")


def spoken_numbers(text: str | None) -> set[str]:
    """Every figure in a piece of text, as plain digits, however it was said. "1,200", "१२००",
    "2.5k", "5 vandalu", "rendu vandalu", "dedh sau" and "2 vela 500" give 1200, 1200, 2500, 500,
    200, 150 and 2500, along with their parts (the 2, 2000 and 500 of the last)."""
    text = unicodedata.normalize("NFC", text or "").lower()
    text = "".join(str(unicodedata.decimal(ch)) if not ch.isascii() and unicodedata.decimal(ch, None) is not None
                   else ch for ch in text)
    out: set[str] = set()
    count: Decimal | None = None    # a number waiting to see whether a scale word follows: the 2 of "2 vela"
    shift: Decimal | None = None    # a fraction said before its number, not yet attached: "sava" in "sava do"
    carried: tuple[Decimal, Decimal] | None = None   # (running total, scale of its last part): "2 vela" awaiting "500"

    def settle(value: Decimal, scale: Decimal | None) -> None:
        """A finished figure. It continues the figure before it if it is the smaller part: 2 vela 500."""
        nonlocal carried
        out.add(number_key(value))
        if carried is not None and (scale if scale is not None else value) < carried[1]:
            value += carried[0]
            out.add(number_key(value))
        carried = (value, scale) if scale is not None else None

    for token in _TOKEN.findall(text):
        kind, value = _lookup(token)
        if kind == "count":
            if shift is not None:
                value, shift = value + shift, None
            elif count is not None:
                settle(count, None)
            count = value
            out.add(number_key(value))
        elif kind == "before":
            if count is not None:
                settle(count, None)
            count, shift = 1 + value, value
        elif kind == "after" and count is not None:
            count += value
            out.add(number_key(count))
        elif kind == "scale" or (kind == "plural" and count is not None):
            settle((count if count is not None else Decimal(1)) * value, value)
            count = shift = None
        else:   # an ordinary word: whatever was pending is complete, and nothing joins across it
            if count is not None:
                settle(count, None)
            count = shift = carried = None
    if count is not None:
        settle(count, None)
    return out
