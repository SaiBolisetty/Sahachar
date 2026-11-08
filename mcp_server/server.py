"""The MCP server: one business brain, reachable over Streamable HTTP, stdio or in-process.

Who is calling decides what they can see and whose data they touch:
  service token   our own channels. All tools. Names the seller per call in request metadata.
  seller token    another MCP client (Claude, ChatGPT, Inspector). Business tools only,
                  bound to one seller. Anything it puts in metadata is ignored.
  stdio           one seller, fixed by the BRAIN_SELLER environment variable at launch.
  in-process      trusted, same as the service token.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import mcp_types as types
from mcp.server.lowlevel import Server

from . import tools as _tools  # noqa: F401  (importing registers every tool)
from .registry import REGISTRY, SERVICE_SCOPES, Identity, dispatch
from .state import AppState

logger = logging.getLogger("brain")

INSTRUCTIONS = """\
This server is the memory and back office of one small Indian business: its people, products,
orders, money, reminders and calendar, held as a graph that grows as the owner talks.

How to use it well:
- Call `recall` before answering questions about a person, product or anything else by name.
- Never do arithmetic yourself. Totals, pending amounts, plans and summaries come from `compute`.
  Any other sum the person asks for goes through `calculate`.
- Save what you learn as you go: `remember_entity` for new people and things, `remember_fact` for
  their properties, `link` for how they are connected.
- Pass the owner's time words ("tomorrow", "repu", "sunday 6pm") straight into `when`/`due`/`day`.
- A write may return status "needs_confirmation". Nothing was saved. Ask the person the question,
  wait for their answer, then call `confirm`. Do not confirm on their behalf.
- A write may return "ambiguous" with candidates. Ask which one, then call again with the id.
- Advice, ideas, writing and explanations need no tool: answer those yourself, and keep your own
  knowledge visibly apart from what the records say.
- If the person wants an action in the outside world that no tool can do, call `request_capability`
  and say so honestly.
"""

TOKEN_CACHE_SECONDS = 60


async def identity_for_token(app: AppState, token: str) -> Identity | None:
    if not token:
        return None
    if hmac.compare_digest(token.encode(), app.settings.mcp_service_token.encode()):
        return Identity(kind="service", scopes=SERVICE_SCOPES, label="service")
    digest = hashlib.sha256(token.encode()).hexdigest()
    cached = app.token_cache.get(digest)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    assert app.db.app is not None
    async with app.db.app.acquire() as conn:
        row = await conn.fetchrow("select seller_id, scopes from app.seller_for_token($1)", digest)
    identity = None
    if row is not None:
        scopes = frozenset(row["scopes"] or ()) - {"ops"}  # a seller token can never reach ops tools
        identity = Identity(kind="seller", seller_id=row["seller_id"], scopes=scopes, label="token")
    app.token_cache[digest] = (time.monotonic() + TOKEN_CACHE_SECONDS, identity)
    return identity


def _bearer(headers: Any) -> str:
    value = headers.get("authorization", "") if headers is not None else ""
    return value[7:].strip() if value.lower().startswith("bearer ") else ""


async def resolve_identity(app: AppState, ctx: Any) -> Identity:
    request = getattr(ctx, "request", None)
    if request is None:
        return app.local_identity
    identity = await identity_for_token(app, _bearer(request.headers))
    if identity is None:
        raise PermissionError("missing or invalid access token")
    return identity


def build_server(app: AppState) -> Server:
    async def on_list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        identity = await resolve_identity(app, ctx)
        listed = []
        for spec in REGISTRY.values():
            if not identity.allows(spec.scope):
                continue
            listed.append(types.Tool(
                name=spec.name,
                description=spec.description,
                input_schema=spec.input_schema(),
                annotations=types.ToolAnnotations(
                    read_only_hint=spec.kind == "read",
                    destructive_hint=spec.destructive,
                    open_world_hint=False,
                ),
                meta={"scope": spec.scope, "kind": spec.kind},
            ))
        return types.ListToolsResult(tools=listed)

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        identity = await resolve_identity(app, ctx)
        meta = dict(ctx.meta or {}) if identity.kind == "service" else {}
        result = await dispatch(app, identity, params.name, params.arguments or {}, meta)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
            structured_content=result,
            is_error=result.get("status") == "error",
        )

    return Server(
        "business-brain", version="0.1.0", title="Business Brain", instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools, on_call_tool=on_call_tool,
    )


class BearerAuth:
    """Rejects HTTP requests without a known token before they reach the MCP layer."""

    def __init__(self, inner: Any, app: AppState) -> None:
        self.inner, self.app = inner, app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.inner(scope, receive, send)
            return
        if scope["path"] == "/health":
            await _respond(send, 200, {"ok": True, "tools": len(REGISTRY)})
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        if await identity_for_token(self.app, _bearer(headers)) is None:
            await _respond(send, 401, {"error": "missing or invalid access token"},
                           [(b"www-authenticate", b'Bearer realm="business-brain"')])
            return
        await self.inner(scope, receive, send)


async def _respond(send: Any, status: int, body: dict[str, Any], extra: list[tuple[bytes, bytes]] | None = None) -> None:
    payload = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), *(extra or [])]})
    await send({"type": "http.response.body", "body": payload})


def build_http_app(app: AppState, server: Server | None = None) -> Any:
    """The ASGI app served at http://host:port/mcp."""
    server = server or build_server(app)
    inner = server.streamable_http_app(
        streamable_http_path="/mcp", json_response=True, stateless_http=True, host=app.settings.mcp_host)
    return BearerAuth(inner, app)
