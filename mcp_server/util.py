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
    0x0E: "e", 0x0F: "e", 0x10: "ai", 0x12: "o", 0x13: "o", 0x14: "au",
}
_MATRAS = {
    0x3E: "a", 0x3F: "i", 0x40: "i", 0x41: "u", 0x42: "u", 0x43: "ru",
    0x46: "e", 0x47: "e", 0x48: "ai", 0x4A: "o", 0x4B: "o", 0x4C: "au",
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


def _indic_offset(ch: str) -> int | None:
    cp = ord(ch)
    for base in _INDIC_BASES:
        if base <= cp < base + 0x80:
            return cp - base
    return None


def romanise(text: str) -> str:
    out: list[str] = []
    pending_a = False  # a consonant's inherent vowel, emitted unless a matra or virama follows
    for ch in text:
        off = _indic_offset(ch)
        if off is None:
            if pending_a:
                out.append("a")
                pending_a = False
            out.append(ch)
            continue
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
    if pending_a:
        out.append("a")
    return "".join(out)


_NON_WORD = re.compile(r"[^a-z0-9#]+")
_REPEAT = re.compile(r"(.)\1+")


def fold(text: str) -> str:
    """Lower-case, romanise, and flatten spelling variation. For matching only, never display."""
    t = romanise(text or "").lower()
    t = _NON_WORD.sub(" ", t)
    words = []
    for w in t.split():
        w = w.replace("th", "t").replace("dh", "d").replace("bh", "b").replace("kh", "k")
        w = w.replace("gh", "g").replace("ph", "p").replace("sh", "s").replace("w", "v")
        w = w.replace("ee", "i").replace("oo", "u").replace("y", "i")
        w = _REPEAT.sub(r"\1", w)
        words.append(w)
    return " ".join(words)


# Case and postposition suffixes that glue onto names in Telugu and Hindi speech:
# "Sunithaki" (to Sunitha), "Saito" (with Sai), "Ravigaru", "Sai se".
_SUFFIXES = (
    "ki", "ku", "ni", "nu", "to", "lo", "di", "ti", "ke", "ko", "ka", "se", "ne",
    "garu", "gari", "gariki", "kosam", "nunchi", "nundi", "valla", "daggara", "akka", "anna",
)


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
_SCALES = (
    (re.compile(r"(k|thousands?|veyyilu|veyyi|veyi|velu|vela|hazaar|hazar|hajaar|hajar)\b|हज़ार|हजार|వేలు|వేల|వెయ్యి"), 1000),
    (re.compile(r"(lakhs?|lacs?|lakshalu|lakshala|laksha)\b|लाख|లక్ష"), 100_000),
    (re.compile(r"(hundreds?|vandalu|vandala|vanda|sau|nooru)\b|सौ|వంద"), 100),
    (re.compile(r"(crores?|kotlu|koti)\b|करोड़|కోటి"), 10_000_000),
)


def number_key(value: Any) -> str:
    """One spelling for a number, so 350, 350.0 and "350.00" compare equal."""
    return format(Decimal(str(value)).normalize(), "f")


def spoken_numbers(text: str | None) -> set[str]:
    """Every figure in a piece of text, as plain digits. "1,200", "१२००", "2.5k", "5 vandalu"
    and "2 vela 500" give 1200, 1200, 2500, 500 and 2500, along with their parts."""
    text = "".join(str(unicodedata.decimal(ch)) if not ch.isascii() and unicodedata.decimal(ch, None) is not None
                   else ch for ch in text or "")
    out: set[str] = set()
    carried: Decimal | None = None   # a scaled figure waiting for its remainder: "2 vela" + "500"
    for m in _FIGURE.finditer(text):
        raw = Decimal(m.group().replace(",", ""))
        rest = text[m.end():].lstrip(" -").lower()
        scaled = next((raw * factor for pattern, factor in _SCALES if pattern.match(rest)), None)
        out.add(number_key(raw))
        if scaled is not None:
            out.add(number_key(scaled))
        if carried is not None:
            out.add(number_key(carried + (scaled if scaled is not None else raw)))
        carried = scaled
    return out
