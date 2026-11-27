"""The Telegram Bot API, as much of it as this channel needs: check that a webhook call really came
from Telegram, send text and buttons, ask for the owner's number, and fetch a voice note or a photo.

Nothing here knows about businesses or the assistant. The bot token is part of every address the
Bot API uses, so no address, and no error that could carry one, is ever logged.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

import httpx

from mcp_server.config import Settings

from ..whatsapp.client import pieces

logger = logging.getLogger("channels")

TEXT_LIMIT = 4096          # one Telegram message
BUTTON_DATA_LIMIT = 64     # bytes in a button's callback data
MEDIA_LIMIT = 12_000_000   # bytes; Telegram's own ceiling for bots is 20 MB


class TelegramError(RuntimeError):
    pass


def webhook_secret(settings: Settings) -> str:
    """What Telegram puts in the X-Telegram-Bot-Api-Secret-Token header of every webhook call.
    Set on its own, or made from the bot token so there is one setting fewer to keep."""
    if settings.telegram_webhook_secret:
        return settings.telegram_webhook_secret
    token = settings.telegram_bot_token or ""
    return hmac.new(token.encode(), b"sahachar-telegram-webhook", hashlib.sha256).hexdigest()


class Telegram:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(70.0, connect=8.0), transport=transport)

    @property
    def ready(self) -> bool:
        return self.settings.telegram_ready

    @property
    def closed(self) -> bool:
        return self._http.is_closed

    async def close(self) -> None:
        await self._http.aclose()

    def from_telegram(self, header: str | None) -> bool:
        return bool(header) and hmac.compare_digest(webhook_secret(self.settings).encode(), (header or "").encode())

    async def call(self, method: str, **params: Any) -> Any:
        if not self.ready:
            raise TelegramError("Telegram is not configured")
        url = f"{self.settings.telegram_api_base}/bot{self.settings.telegram_bot_token}/{method}"
        try:
            response = await self._http.post(url, json={k: v for k, v in params.items() if v is not None})
        except httpx.HTTPError as e:
            raise TelegramError(f"Telegram could not be reached ({type(e).__name__})") from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400 or not body.get("ok"):
            raise TelegramError(f"Telegram refused {method} ({response.status_code}) "
                                f"{str(body.get('description') or '')[:200]}".strip())
        return body.get("result")

    # ----- setting up -------------------------------------------------------

    async def set_webhook(self, url: str) -> None:
        await self.call("setWebhook", url=url, secret_token=webhook_secret(self.settings),
                        allowed_updates=["message", "callback_query"], drop_pending_updates=False)

    async def delete_webhook(self) -> None:
        await self.call("deleteWebhook", drop_pending_updates=False)

    async def updates(self, offset: int | None, timeout: int = 50) -> list[dict[str, Any]]:
        return await self.call("getUpdates", offset=offset, timeout=timeout,
                               allowed_updates=["message", "callback_query"]) or []

    async def me(self) -> dict[str, Any]:
        return await self.call("getMe") or {}

    # ----- incoming media ---------------------------------------------------

    async def media(self, file_id: str) -> bytes:
        info = await self.call("getFile", file_id=file_id) or {}
        if int(info.get("file_size") or 0) > MEDIA_LIMIT:
            raise TelegramError("that file is too large")
        path = str(info.get("file_path") or "")
        if not path or ".." in path:
            raise TelegramError("Telegram gave no usable file path")
        try:
            data = await self._http.get(f"{self.settings.telegram_api_base}/file/bot{self.settings.telegram_bot_token}/{path}")
        except httpx.HTTPError as e:
            raise TelegramError(f"the file could not be downloaded ({type(e).__name__})") from None
        if data.status_code != 200:
            raise TelegramError(f"the file could not be downloaded ({data.status_code})")
        if len(data.content) > MEDIA_LIMIT:
            raise TelegramError("that file is too large")
        return data.content

    # ----- outgoing ---------------------------------------------------------

    async def send_text(self, chat_id: int, text: str, markup: dict[str, Any] | None = None) -> None:
        parts = pieces(text, TEXT_LIMIT) or ["…"]
        for n, part in enumerate(parts):
            last = n == len(parts) - 1
            await self.call("sendMessage", chat_id=chat_id, text=part, link_preview_options={"is_disabled": True},
                            reply_markup=markup if last else None)

    async def send_buttons(self, chat_id: int, text: str, buttons: list[dict[str, str]]) -> None:
        """Buttons under the message, in one row. A tap comes back as a callback query."""
        row = [{"text": b["title"][:40], "callback_data": b["id"].encode()[:BUTTON_DATA_LIMIT].decode(errors="ignore")}
               for b in buttons[:3]]
        await self.send_text(chat_id, text, {"inline_keyboard": [row]})

    async def ask_for_number(self, chat_id: int, text: str, label: str) -> None:
        """A keyboard with one button that shares the person's own number, verified by Telegram."""
        await self.send_text(chat_id, text, {"keyboard": [[{"text": label, "request_contact": True}]],
                                             "resize_keyboard": True, "one_time_keyboard": True})

    async def send_plain(self, chat_id: int, text: str) -> None:
        """A message that also takes away the share-your-number keyboard."""
        await self.send_text(chat_id, text, {"remove_keyboard": True})

    async def answer_tap(self, callback_id: str, text: str | None = None) -> None:
        try:
            await self.call("answerCallbackQuery", callback_query_id=callback_id, text=(text or None) and text[:190])
        except TelegramError as e:
            logger.info("could not answer a Telegram button tap: %s", e)

    async def typing(self, chat_id: int, action: str = "typing") -> None:
        """"typing…" at the top of the chat while the assistant works. Cosmetic, so never fatal."""
        try:
            await self.call("sendChatAction", chat_id=chat_id, action=action)
        except TelegramError as e:
            logger.info("could not show typing on Telegram: %s", e)
