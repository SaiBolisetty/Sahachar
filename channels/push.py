"""Web Push: a reminder or the morning brief on the owner's phone when the app is closed.

The standard, with no vendor in between: the message is encrypted to the one browser that
subscribed (RFC 8291), so the push service that carries it cannot read it, and each request is
signed with this server's own key (VAPID, RFC 8292) so the push service knows who is sending.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import struct
import time
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from mcp_server.config import Settings

logger = logging.getLogger("channels")


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_private_key() -> str:
    """A fresh VAPID key, in the spelling VAPID_PRIVATE_KEY expects."""
    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return b64u(number.to_bytes(32, "big"))


def load_private(text: str) -> ec.EllipticCurvePrivateKey:
    text = text.strip()
    if text.startswith("-----BEGIN"):
        return serialization.load_pem_private_key(text.encode(), password=None)  # type: ignore[return-value]
    return ec.derive_private_key(int.from_bytes(unb64u(text), "big"), ec.SECP256R1())


def point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _hkdf(secret: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def encrypt(message: bytes, p256dh: str, auth: str) -> bytes:
    """One aes128gcm record that only the subscribed browser can open."""
    theirs = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64u(p256dh))
    ours = ec.generate_private_key(ec.SECP256R1())          # a new key for every message
    our_point, their_point = point(ours.public_key()), point(theirs)
    shared = ours.exchange(ec.ECDH(), theirs)
    key_material = _hkdf(shared, unb64u(auth), b"WebPush: info\x00" + their_point + our_point, 32)
    salt = os.urandom(16)
    key = _hkdf(key_material, salt, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(key_material, salt, b"Content-Encoding: nonce\x00", 12)
    sealed = AESGCM(key).encrypt(nonce, message + b"\x02", None)     # 0x02 marks the last record
    return salt + struct.pack("!I", 4096) + bytes([len(our_point)]) + our_point + sealed


class Push:
    def __init__(self, settings: Settings, brain: Callable[[], Any],
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings, self._brain = settings, brain
        self._key = load_private(settings.vapid_private_key) if settings.vapid_private_key else None
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), transport=transport)

    @property
    def ready(self) -> bool:
        return self._key is not None

    @property
    def public_key(self) -> str | None:
        """What a browser needs in order to subscribe to this server."""
        return b64u(point(self._key.public_key())) if self._key else None

    async def close(self) -> None:
        await self._http.aclose()

    def _signature(self, endpoint: str) -> str:
        where = urlsplit(endpoint)
        token = jwt.encode({"aud": f"{where.scheme}://{where.netloc}", "exp": int(time.time()) + 12 * 3600,
                            "sub": self.settings.vapid_subject}, self._key, algorithm="ES256")
        return f"vapid t={token}, k={self.public_key}"

    async def notify(self, seller_id: str, sent: dict[str, Any]) -> dict[str, Any]:
        """Put `sent["text"]` on every device this owner has turned notifications on for."""
        if not self.ready:
            return {"sent": 0, "reason": "push is not configured"}
        targets = (await self._brain().call("push_targets", {"seller_id": seller_id})).get("targets") or []
        body = json.dumps({"title": sent.get("title") or "Sahachar", "body": str(sent["text"])[:400],
                           "url": "/", "tag": "reminder" if sent.get("commitment") else "brief"}, ensure_ascii=False).encode()
        delivered = 0
        for target in targets:
            ok, gone = False, False
            try:
                response = await self._http.post(
                    target["endpoint"], content=encrypt(body, target["p256dh"], target["auth"]),
                    headers={"Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                             "TTL": "43200", "Urgency": "normal", "Authorization": self._signature(target["endpoint"])})
                ok, gone = response.status_code in (200, 201, 202), response.status_code in (404, 410)
            except Exception as e:  # noqa: BLE001
                logger.info("a push could not be sent: %s", type(e).__name__)
            delivered += ok
            await self._brain().call("push_result", {"endpoint": target["endpoint"], "ok": ok, "gone": gone})
        return {"sent": delivered, "of": len(targets)}
