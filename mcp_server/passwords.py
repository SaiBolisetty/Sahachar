"""Password hashing for the operator's own sign-in: PBKDF2-HMAC-SHA256 with a random salt.

Stored form: ``pbkdf2$<rounds>$<salt hex>$<hash hex>``. Checking a missing or malformed record still
does the full work against a dummy, so a wrong user name takes as long as a wrong password.
"""
from __future__ import annotations

import hashlib
import hmac
import os

ROUNDS = 310_000
_DUMMY = "pbkdf2$310000$" + "00" * 16 + "$" + "00" * 32


def hash_password(password: str, salt: bytes | None = None, rounds: int = ROUNDS) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return f"pbkdf2${rounds}${salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str | None) -> bool:
    record = stored if stored and stored.count("$") == 3 else _DUMMY
    try:
        _, rounds, salt_hex, _ = record.split("$")
        again = hash_password(password, bytes.fromhex(salt_hex), int(rounds))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(again, record) and record is not _DUMMY
