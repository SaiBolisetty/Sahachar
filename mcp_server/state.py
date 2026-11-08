"""Process-wide state for the core: settings, database, Vertex client, embedder."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from .config import Settings, get_settings
from .db import Database
from .embeddings import Embedder
from .registry import SERVICE_SCOPES, Identity

logger = logging.getLogger("brain")


def make_genai_client(settings: Settings) -> Any | None:
    """A google-genai client on Vertex AI, or None when credentials are missing."""
    if not settings.vertex_ready:
        return None
    from google import genai
    from google.oauth2 import service_account

    credentials = service_account.Credentials.from_service_account_info(
        settings.vertex_credentials, scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    import httpx
    from google.genai import types

    # httpx drops an idle connection after five seconds, so a message sent a little after the
    # last one would pay for a new TLS handshake. Keep connections for four minutes instead.
    keep = {"limits": httpx.Limits(max_connections=40, max_keepalive_connections=20, keepalive_expiry=240)}
    # A busy moment at Vertex (429) or a passing server error must not cost the owner their message.
    retry = types.HttpRetryOptions(attempts=4, initial_delay=0.7, max_delay=6.0, exp_base=2.0, jitter=0.3,
                                   http_status_codes=[408, 429, 500, 502, 503, 504])
    return genai.Client(
        vertexai=True, project=settings.vertex_project, location=settings.vertex_location, credentials=credentials,
        http_options=types.HttpOptions(client_args=keep, async_client_args=keep, retry_options=retry),
    )


def make_chat_client(settings: Settings) -> Any | None:
    """The chat model the assistant talks to, chosen by AI_PROVIDER. Both kinds answer to the same
    calls (`client.aio.models...`), so nothing that uses one needs to know which it has."""
    if settings.ai_provider == "deepseek":
        if not settings.chat_ready:
            return None
        from .openai_style import OpenAIStyleClient

        return OpenAIStyleClient(settings.deepseek_base_url, settings.deepseek_api_key, settings.deepseek_model,
                                 reasoning_effort=settings.deepseek_reasoning_effort)
    return make_genai_client(settings)


@dataclass
class AppState:
    settings: Settings
    db: Database
    genai: Any | None           # Google, for embeddings and web lookups
    embedder: Embedder
    chat: Any | None = None     # the chat model in use, which may be the same client
    # Identity used when a call does not arrive over HTTP: in-process callers are trusted
    # (service); the stdio entry point replaces this with a single bound seller.
    local_identity: Identity = Identity(kind="service", scopes=SERVICE_SCOPES, label="in-process")
    background: set[asyncio.Task] = field(default_factory=set)
    token_cache: dict[str, tuple[float, Identity | None]] = field(default_factory=dict)

    @classmethod
    async def create(cls, settings: Settings | None = None) -> "AppState":
        settings = settings or get_settings()
        db = Database(settings)
        await db.start()
        client = None
        try:
            client = make_genai_client(settings)
        except Exception:  # noqa: BLE001
            logger.exception("could not create the Vertex AI client; continuing without it")
        chat = client
        if settings.ai_provider != "google":
            try:
                chat = make_chat_client(settings)
            except Exception:  # noqa: BLE001
                logger.exception("could not create the chat model client; continuing without it")
                chat = None
        return cls(settings=settings, db=db, genai=client, embedder=Embedder(settings, client), chat=chat)

    async def drain(self, timeout: float = 20.0) -> None:
        """Wait for background follow-ups (embeddings) to finish. Used by tests and shutdown."""
        pending = [t for t in self.background if not t.done()]
        if pending:
            await asyncio.wait(pending, timeout=timeout)

    async def close(self) -> None:
        await self.drain(5.0)
        await self.db.stop()
