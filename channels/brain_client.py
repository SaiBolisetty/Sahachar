"""The channels' connection to the core. Channels never touch the database: everything they
read or write goes through MCP tools, the same ones any other MCP client would call.

Brain(url=..., token=...)   Streamable HTTP, with the service token.
Brain(server=...)           in-process, for tests and single-process setups.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from mcp import Client

logger = logging.getLogger("channels")


class BrainError(RuntimeError):
    pass


class Brain:
    def __init__(self, *, url: str | None = None, token: str | None = None, server: Any | None = None) -> None:
        if (url is None) == (server is None):
            raise ValueError("give exactly one of url or server")
        self._url, self._token, self._server = url, token, server
        self._client: Client | None = None
        self._owner: asyncio.Task | None = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._error: BaseException | None = None
        self._tools: list[Any] | None = None
        self._lock = asyncio.Lock()

    async def _own(self) -> None:
        """Enter and exit the client in one task; the SDK's task groups require that."""
        http = None
        try:
            if self._server is not None:
                target: Any = self._server
            else:
                from mcp.client.streamable_http import streamable_http_client
                from mcp.shared._httpx_utils import create_mcp_http_client

                http = create_mcp_http_client(headers={"Authorization": f"Bearer {self._token}"})
                await http.__aenter__()
                target = streamable_http_client(self._url, http_client=http)
            async with Client(target) as client:
                self._client = client
                self._ready.set()
                await self._stop.wait()
        except BaseException as e:  # noqa: BLE001
            self._error = e
            self._ready.set()
            if not isinstance(e, asyncio.CancelledError):
                logger.warning("brain connection ended: %s: %s", type(e).__name__, e)
        finally:
            self._client = None
            if http is not None:
                await http.__aexit__(None, None, None)

    async def start(self, retries: int = 40, delay: float = 0.25) -> None:
        last: BaseException | None = None
        for _ in range(retries):
            self._ready, self._stop, self._error = asyncio.Event(), asyncio.Event(), None
            self._owner = asyncio.create_task(self._own())
            await self._ready.wait()
            if self._client is not None:
                return
            last = self._error
            await asyncio.sleep(delay)
        raise BrainError(f"could not connect to the brain: {last}")

    async def stop(self) -> None:
        self._stop.set()
        if self._owner is not None:
            try:
                await asyncio.wait_for(self._owner, timeout=10)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                self._owner.cancel()
        self._owner = None

    async def _ensure(self) -> Client:
        if self._client is None:
            async with self._lock:
                if self._client is None:
                    await self.start(retries=8)
        assert self._client is not None
        return self._client

    async def call(
        self, tool: str, args: dict[str, Any] | None = None, *, seller_id: Any = None, turn_id: Any = None,
        channel: str | None = None, thread_key: str | None = None,
    ) -> dict[str, Any]:
        """Call one tool. Seller, turn and channel travel as request metadata, which the
        core honours only for the trusted service identity."""
        meta = {k: str(v) for k, v in (("seller_id", seller_id), ("turn_id", turn_id), ("channel", channel),
                                       ("thread_key", thread_key)) if v}
        client = await self._ensure()
        try:
            result = await client.call_tool(tool, args or {}, meta=meta or None)
        except Exception as first:  # noqa: BLE001
            logger.warning("brain call %s failed (%s); reconnecting once", tool, type(first).__name__)
            await self.stop()
            client = await self._ensure()
            result = await client.call_tool(tool, args or {}, meta=meta or None)
        if result.structured_content is not None:
            return result.structured_content
        text = next((c.text for c in result.content if getattr(c, "type", "") == "text"), "{}")
        return json.loads(text)

    async def tools(self, scopes: tuple[str, ...] = ("business",)) -> list[Any]:
        """Tool definitions for the given scopes. The agent hands the business ones to the model."""
        if self._tools is None:
            client = await self._ensure()
            self._tools = list((await client.list_tools(cache_mode="refresh")).tools)
        return [t for t in self._tools if (t.meta or {}).get("scope") in scopes]
