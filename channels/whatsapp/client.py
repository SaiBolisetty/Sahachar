"""The Meta WhatsApp Cloud API, as much of it as this channel needs: check that a webhook
really came from Meta, send text, buttons and templates, and fetch a voice note or a photo.

Nothing here knows about businesses or the assistant. It never logs a token or a message body.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

import httpx

from mcp_server.config import Settings

logger = logging.getLogger("channels")

TEXT_LIMIT = 4096          # one WhatsApp text message
BUTTON_BODY_LIMIT = 1024   # the text above reply buttons
BUTTON_TITLE_LIMIT = 20
MEDIA_LIMIT = 12_000_000   # bytes; the same ceiling as a recording on the web console


class WhatsAppError(RuntimeError):
    pass


def pieces(text: str, limit: int = TEXT_LIMIT) -> list[str]:
    """A long reply as several messages, cut at line ends where possible."""
    text, out = text.strip(), []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        out.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return out + [text] if text else out


class WhatsApp:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0), transport=transport)

    @property
    def ready(self) -> bool:
        return self.settings.whatsapp_ready

    async def close(self) -> None:
        await self._http.aclose()

    # ----- incoming ---------------------------------------------------------

    def signed_by_meta(self, body: bytes, header: str | None) -> bool:
        """Meta signs every webhook body with the app secret. Anything else is not from Meta."""
        secret = self.settings.whatsapp_app_secret
        if not secret or not header or not header.startswith("sha256="):
            return False
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, header[7:].strip().lower())

    def right_verify_token(self, token: str | None) -> bool:
        wanted = self.settings.whatsapp_verify_token
        return bool(wanted) and hmac.compare_digest(wanted.encode(), (token or "").encode())

    async def media(self, media_id: str) -> tuple[bytes, str]:
        """The bytes and type of a voice note or photo the owner sent."""
        auth = {"Authorization": f"Bearer {self.settings.whatsapp_token}"}
        meta = await self._http.get(f"{self.settings.whatsapp_api_base}/{media_id}", headers=auth)
        if meta.status_code != 200:
            raise WhatsAppError(f"could not look up the media ({meta.status_code})")
        info = meta.json()
        if int(info.get("file_size") or 0) > MEDIA_LIMIT:
            raise WhatsAppError("that file is too large")
        url = str(info.get("url") or "")
        if not url.startswith("https://"):
            raise WhatsAppError("the media address is not a secure one")
        data = await self._http.get(url, headers=auth)
        if data.status_code != 200:
            raise WhatsAppError(f"could not download the media ({data.status_code})")
        if len(data.content) > MEDIA_LIMIT:
            raise WhatsAppError("that file is too large")
        return data.content, str(info.get("mime_type") or data.headers.get("content-type") or "application/octet-stream")

    # ----- outgoing ---------------------------------------------------------

    async def _send(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.ready:
            raise WhatsAppError("WhatsApp is not configured")
        response = await self._http.post(
            f"{self.settings.whatsapp_api_base}/{self.settings.whatsapp_phone_number_id}/messages",
            headers={"Authorization": f"Bearer {self.settings.whatsapp_token}"},
            json={"messaging_product": "whatsapp", **payload})
        if response.status_code >= 400:
            detail = ""
            try:
                detail = str((response.json().get("error") or {}).get("message") or "")[:200]
            except ValueError:
                pass
            raise WhatsAppError(f"WhatsApp refused the message ({response.status_code}) {detail}".strip())
        return response.json()

    async def send_text(self, to: str, text: str) -> None:
        for part in pieces(text):
            await self._send({"recipient_type": "individual", "to": to, "type": "text",
                              "text": {"body": part, "preview_url": False}})

    async def send_buttons(self, to: str, text: str, buttons: list[dict[str, str]]) -> None:
        """Up to three reply buttons under a message. A longer text goes ahead as plain text."""
        parts = pieces(text, BUTTON_BODY_LIMIT)
        for part in parts[:-1]:
            await self.send_text(to, part)
        await self._send({"recipient_type": "individual", "to": to, "type": "interactive", "interactive": {
            "type": "button", "body": {"text": parts[-1] if parts else "?"},
            "action": {"buttons": [
                {"type": "reply", "reply": {"id": b["id"][:256], "title": b["title"][:BUTTON_TITLE_LIMIT]}}
                for b in buttons[:3]]}}})

    async def send_template(self, to: str, text: str) -> None:
        """Outside the 24 hours after the owner's last message WhatsApp only lets a business send
        an approved template. The template has one variable in its body: the message."""
        flat = " · ".join(line.strip() for line in text.splitlines() if line.strip())[:1000]
        await self._send({"to": to, "type": "template", "template": {
            "name": self.settings.whatsapp_template, "language": {"code": self.settings.whatsapp_template_language},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": flat}]}]}})

    async def seen(self, message_id: str) -> None:
        """Blue ticks and "typing…" while the assistant works. Purely cosmetic, so never fatal."""
        try:
            await self._send({"status": "read", "message_id": message_id, "typing_indicator": {"type": "text"}})
        except Exception as e:  # noqa: BLE001
            logger.info("could not mark a WhatsApp message as read: %s", type(e).__name__)
