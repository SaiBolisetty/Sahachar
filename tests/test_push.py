"""Web Push, checked from the browser's side: the message can be opened only with the
subscriber's own key, the request is signed by this server, and dead subscriptions are dropped."""
from __future__ import annotations

import dataclasses
import json
import os
import struct

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from channels import push as wp
from tests.conftest import make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


class Browser:
    """The subscribing browser: it alone holds the private key a push is encrypted to."""

    def __init__(self) -> None:
        self.key, self.auth = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
        self.p256dh = wp.b64u(wp.point(self.key.public_key()))

    def open(self, body: bytes) -> bytes:
        salt, (record_size,), length = body[:16], struct.unpack("!I", body[16:20]), body[20]
        sender, sealed = body[21:21 + length], body[21 + length:]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))
        material = wp._hkdf(shared, self.auth, b"WebPush: info\x00" + wp.point(self.key.public_key()) + sender, 32)
        key = wp._hkdf(material, salt, b"Content-Encoding: aes128gcm\x00", 16)
        nonce = wp._hkdf(material, salt, b"Content-Encoding: nonce\x00", 12)
        plain = AESGCM(key).decrypt(nonce, sealed, None)
        assert record_size == 4096 and plain.endswith(b"\x02")
        return plain[:-1]


def test_only_the_subscribed_browser_can_read_a_push():
    mine, someone_else = Browser(), Browser()
    body = wp.encrypt("Gurthu chestunnanu: Lakshmi ₹500".encode(), mine.p256dh, wp.b64u(mine.auth))
    assert mine.open(body).decode() == "Gurthu chestunnanu: Lakshmi ₹500"
    assert b"Lakshmi" not in body                                   # the push service sees only ciphertext
    with pytest.raises(Exception):
        someone_else.open(body)
    assert wp.encrypt(b"x", mine.p256dh, wp.b64u(mine.auth)) != wp.encrypt(b"x", mine.p256dh, wp.b64u(mine.auth))


async def test_a_notification_is_signed_delivered_and_dead_browsers_are_forgotten(app, brain):
    seller = await make_seller(brain)
    alive, dead = Browser(), Browser()
    for name, browser in (("alive", alive), ("dead", dead)):
        await brain.call("push_subscribe", {"seller_id": seller, "endpoint": f"https://fcm.googleapis.com/fcm/send/{name}",
                                            "p256dh": browser.p256dh, "auth": wp.b64u(browser.auth)})
    got: list[httpx.Request] = []

    def push_service(request: httpx.Request) -> httpx.Response:
        got.append(request)
        return httpx.Response(410 if request.url.path.endswith("/dead") else 201)

    settings = dataclasses.replace(app.settings, vapid_private_key=wp.new_private_key(), vapid_subject="mailto:test@example.com")
    sender = wp.Push(settings, lambda: brain, transport=httpx.MockTransport(push_service))
    try:
        result = await sender.notify(seller, {"text": "Ee roju 2 orders ivvali", "commitment": "ab12cd34"})
        assert result == {"sent": 1, "of": 2}
        request = next(r for r in got if r.url.path.endswith("/alive"))
        assert request.headers["content-encoding"] == "aes128gcm" and request.headers["ttl"] == "43200"
        token = request.headers["authorization"].split("t=")[1].split(",")[0]
        claims = jwt.decode(token, wp.load_private(settings.vapid_private_key).public_key(), algorithms=["ES256"],
                            audience="https://fcm.googleapis.com")
        assert claims["sub"] == "mailto:test@example.com"
        assert request.headers["authorization"].endswith("k=" + sender.public_key)
        shown = json.loads(alive.open(request.content))
        assert shown == {"title": "Sahachar", "body": "Ee roju 2 orders ivvali", "url": "/", "tag": "reminder"}
        left = (await brain.call("push_targets", {"seller_id": seller}))["targets"]
        assert [t["endpoint"].rsplit("/", 1)[1] for t in left] == ["alive"]       # the dead one is gone
    finally:
        await sender.close()
        await purge_seller(app, seller)


async def test_without_a_key_push_is_simply_off(app, brain):
    off = wp.Push(dataclasses.replace(app.settings, vapid_private_key=None), lambda: brain)
    assert not off.ready and off.public_key is None
    assert (await off.notify("any", {"text": "x"}))["sent"] == 0
    await off.close()
