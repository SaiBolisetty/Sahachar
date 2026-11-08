"""Time-based one-time codes (RFC 6238, SHA-1, 30 seconds, 6 digits): what any authenticator app makes.

No dependency; the whole thing is an HMAC. `verify` returns the time counter a code matched, so the
caller can refuse a code that was already used.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP = 30
DIGITS = 6


def new_secret() -> str:
    """A fresh base32 secret (160 bits), the form authenticator apps take."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def now_counter(at: float | None = None) -> int:
    return int((time.time() if at is None else at) // STEP)


def code_at(secret: str, counter: int) -> str:
    mac = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return f"{number:0{DIGITS}d}"


def verify(secret: str, code: str, at: float | None = None, window: int = 1) -> int | None:
    """The counter the code is good for (now, or one step either side), else None. Every candidate is
    compared, so timing gives nothing away."""
    given = (code or "").strip().replace(" ", "")
    centre = now_counter(at)
    matched = None
    for counter in range(centre - window, centre + window + 1):
        if hmac.compare_digest(code_at(secret, counter), given):
            matched = counter
    return matched


def otpauth_uri(secret: str, user: str, issuer: str = "Sahachar") -> str:
    """What the authenticator app scans or has typed in."""
    return (f"otpauth://totp/{quote(issuer)}:{quote(user)}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP}")
