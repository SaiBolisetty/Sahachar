"""The tool registry and the single path every tool call takes.

A tool is a pydantic model for its arguments plus an async handler. `dispatch` is the only
entry point: it checks the caller's scope, validates arguments, binds one seller, logs the
call and its result as events, and links the nodes the call touched.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time as _time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
from pydantic import BaseModel, ValidationError

from .util import jsonable

if TYPE_CHECKING:
    from .state import AppState

logger = logging.getLogger("brain")

Scope = Literal["business", "convenience", "ops"]
Kind = Literal["read", "write", "control"]


class ToolProblem(Exception):
    """Raised by a tool when it cannot proceed. Becomes a normal, non-error result the
    caller (usually a model) can read and act on."""

    def __init__(self, status: str, *problems: str, **extra: Any) -> None:
        super().__init__("; ".join(problems))
        self.status = status
        self.problems = list(problems)
        self.extra = extra


@dataclass(frozen=True)
class Identity:
    kind: Literal["service", "seller"]
    seller_id: UUID | None = None
    scopes: frozenset[str] = frozenset({"business", "convenience"})
    label: str = ""

    def allows(self, scope: str) -> bool:
        return scope in self.scopes


SERVICE_SCOPES = frozenset({"business", "convenience", "ops"})


@dataclass
class SellerCtx:
    """Everything a seller-bound tool handler needs."""

    app: "AppState"
    conn: asyncpg.Connection
    identity: Identity
    seller: dict[str, Any]
    now: datetime
    turn_id: UUID | None = None
    call_event_id: UUID | None = None
    channel: str = "mcp"
    thread_key: str = "mcp"
    must_ask: str | None = None     # set by hold_for_owner: whatever this call plans is asked, never saved
    touched: set[str] = field(default_factory=set)
    after_commit: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    _directory: list[dict[str, Any]] | None = None
    _turn_mentions: list[dict[str, Any]] | None = None

    async def turn_mentions(self) -> list[dict[str, Any]]:
        """The nodes the owner's own words matched in this turn, as recorded by turn_begin.
        Empty outside an agent turn (for example, a third-party MCP client)."""
        if self._turn_mentions is None:
            found = None
            if self.turn_id is not None:
                found = await self.conn.fetchval(
                    "select payload->'mentions' from events where parent_event_id = $1 and kind = 'context'"
                    " order by occurred_at limit 1", self.turn_id)
            self._turn_mentions = found or []
        return self._turn_mentions

    @property
    def seller_id(self) -> UUID:
        return self.seller["id"]

    @property
    def business_entity_id(self) -> UUID:
        return self.seller["business_entity_id"]

    def touch(self, *entity_ids: Any) -> None:
        for e in entity_ids:
            if e:
                self.touched.add(str(e))

    async def directory(self, refresh: bool = False) -> list[dict[str, Any]]:
        """Every active node's id, kind, name and aliases. Small for a micro business,
        and it lets matching happen in one place, across scripts."""
        if self._directory is None or refresh:
            rows = await self.conn.fetch(
                "select id, kind, name, aliases, phone from entities where status = 'active' order by created_at"
            )
            self._directory = [dict(r) for r in rows]
        return self._directory


@dataclass
class ToolSpec:
    name: str
    description: str
    model: type[BaseModel]
    handler: Callable[..., Awaitable[dict[str, Any]]]
    scope: Scope = "business"
    kind: Kind = "read"
    needs_seller: bool = True
    log: bool = True
    destructive: bool = False
    _schema: dict[str, Any] | None = None

    def input_schema(self) -> dict[str, Any]:
        if self._schema is None:
            self._schema = clean_schema(self.model.model_json_schema())
        return self._schema


REGISTRY: dict[str, ToolSpec] = {}


def tool(
    name: str,
    *,
    model: type[BaseModel],
    description: str,
    scope: Scope = "business",
    kind: Kind = "read",
    needs_seller: bool = True,
    log: bool = True,
    destructive: bool = False,
) -> Callable[[Callable[..., Awaitable[dict[str, Any]]]], Callable[..., Awaitable[dict[str, Any]]]]:
    def decorator(fn: Callable[..., Awaitable[dict[str, Any]]]) -> Callable[..., Awaitable[dict[str, Any]]]:
        if name in REGISTRY:
            raise RuntimeError(f"tool {name} registered twice")
        REGISTRY[name] = ToolSpec(
            name=name, description=" ".join(description.split()), model=model, handler=fn,
            scope=scope, kind=kind, needs_seller=needs_seller, log=log, destructive=destructive,
        )
        return fn

    return decorator


def clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Pydantic's JSON schema, flattened so every model and every MCP client reads it the
    same way: no $ref/$defs, no titles, and Optional[X] written as plain X."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            target = copy.deepcopy(defs[node["$ref"].split("/")[-1]])
            extra = {k: v for k, v in node.items() if k != "$ref"}
            return walk({**target, **extra})
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key in ("title", "$defs"):
                continue
            if key == "default" and value is None:
                continue
            if key in ("anyOf", "oneOf") and isinstance(value, list):
                non_null = [v for v in value if not (isinstance(v, dict) and v.get("type") == "null")]
                if len(non_null) == 1:
                    out.update(walk(non_null[0]))
                    continue
                out[key] = [walk(v) for v in non_null]
                continue
            if key == "properties" and isinstance(value, dict):
                out[key] = {k: walk(v) for k, v in value.items()}
                continue
            out[key] = walk(value)
        return out

    cleaned = walk(schema)
    cleaned.setdefault("type", "object")
    cleaned.setdefault("properties", {})
    return cleaned


def _without_long_text(value: Any, path: str, left_out: list[str], longest: int = 800) -> Any:
    """The same value with every text longer than `longest` taken out and noted by its path."""
    if isinstance(value, dict):
        return {k: _without_long_text(v, f"{path}.{k}" if path else str(k), left_out, longest) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_long_text(v, f"{path}[{i}]", left_out, longest) for i, v in enumerate(value)]
    if isinstance(value, str) and len(value) > longest:
        left_out.append(f"{path} ({len(value)} characters)")
        return None
    return value


def _trim(value: Any, limit: int = 6000) -> Any:
    """Keep event payloads bounded. A big result first loses its longest texts (a page of HTML, a long
    answer), so its shape survives for the screens that read it back; only then is it cut to a preview."""
    import json

    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return value
    if isinstance(value, dict):
        left_out: list[str] = []
        slim = _without_long_text(value, "", left_out)
        slim["left_out"] = left_out
        text = json.dumps(slim, ensure_ascii=False, default=str)
        if len(text) <= limit:
            return slim
    return {"truncated": True, "preview": text[:limit]}


async def load_seller(conn: asyncpg.Connection, seller_id: UUID | str) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        "select id, phone, display_name, business_name, primary_language, timezone, settings,"
        " business_entity_id, onboarded_at from sellers where id = $1",
        seller_id,
    )
    return dict(row) if row else None


async def dispatch(
    app: "AppState", identity: Identity, name: str, arguments: dict[str, Any] | None, meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    meta = meta or {}
    spec = REGISTRY.get(name)
    if spec is None or not identity.allows(spec.scope):
        return {"status": "error", "problems": [f"unknown tool '{name}'"]}
    try:
        args = spec.model.model_validate(arguments or {})
    except ValidationError as e:
        problems = [f"{'.'.join(str(p) for p in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors()]
        return {"status": "invalid", "problems": problems}

    if not spec.needs_seller:
        try:
            return jsonable(await spec.handler(app, identity, args))
        except ToolProblem as p:
            return {"status": p.status, "problems": p.problems, **jsonable(p.extra)}
        except Exception as e:  # noqa: BLE001
            logger.exception("ops tool %s failed", name)
            return {"status": "error", "problems": [f"{type(e).__name__}: {e}"]}

    # Seller identity comes from the connection. Only the trusted service identity may
    # name a seller per call, through request metadata.
    seller_id = identity.seller_id or (meta.get("seller_id") if identity.kind == "service" else None)
    if not seller_id:
        return {"status": "error", "problems": ["no seller is bound to this connection"]}
    trusted = identity.kind == "service"
    turn_id = meta.get("turn_id") if trusted else None
    channel = (meta.get("channel") if trusted else None) or ("mcp" if identity.kind == "seller" else "system")
    thread_key = (meta.get("thread_key") if trusted else None) or channel

    started = _time.perf_counter()
    after_commit: list[Callable[[], Awaitable[None]]] = []
    try:
        async with app.db.seller_tx(seller_id) as conn:
            seller = await load_seller(conn, seller_id)
            if seller is None:
                return {"status": "error", "problems": ["seller not found"]}
            now = datetime.now(ZoneInfo(seller["timezone"] or "Asia/Kolkata"))
            sc = SellerCtx(
                app=app, conn=conn, identity=identity, seller=seller, now=now,
                turn_id=UUID(str(turn_id)) if turn_id else None, channel=channel, thread_key=thread_key,
            )
            if spec.log:
                sc.call_event_id = await conn.fetchval(
                    "insert into events (seller_id, channel, kind, actor, thread_key, parent_event_id, payload)"
                    " values ($1, $2, 'tool_call', 'assistant', $3, $4, $5) returning id",
                    sc.seller_id, channel, thread_key, sc.turn_id,
                    {"tool": name, "args": _trim(jsonable(args.model_dump(exclude_none=True)))},
                )
            try:
                async with conn.transaction():  # savepoint: a failed tool leaves no half-written rows
                    result = jsonable(await spec.handler(sc, args))
            except ToolProblem as p:
                result = {"status": p.status, "problems": p.problems, **jsonable(p.extra)}
                sc.after_commit.clear()
            except Exception as e:  # noqa: BLE001
                logger.exception("tool %s failed", name)
                result = {"status": "error", "problems": [f"{type(e).__name__}: {e}"]}
                sc.after_commit.clear()
            result.setdefault("status", "ok")
            if spec.log:
                ms = int((_time.perf_counter() - started) * 1000)
                await conn.execute(
                    "insert into events (seller_id, channel, kind, actor, thread_key, parent_event_id, payload)"
                    " values ($1, $2, 'tool_result', 'system', $3, $4, $5)",
                    sc.seller_id, channel, thread_key, sc.call_event_id,
                    {"tool": name, "status": result["status"], "ms": ms, "result": _trim(result)},
                )
                if sc.touched and result["status"] not in ("error",):
                    await conn.execute(
                        "insert into event_entities (seller_id, event_id, entity_id, role)"
                        " select $1, $2, e.id, $4 from entities e where e.id = any($3::uuid[])"
                        " on conflict do nothing",
                        sc.seller_id, sc.call_event_id, list(sc.touched),
                        "updated" if spec.kind == "write" else "mentioned",
                    )
            after_commit = sc.after_commit
    except Exception as e:  # noqa: BLE001
        logger.exception("dispatch of %s failed", name)
        return {"status": "error", "problems": [f"{type(e).__name__}: {e}"]}

    for callback in after_commit:  # embeddings and other slow follow-ups, never inside the transaction
        task = asyncio.create_task(_run_quietly(callback))
        app.background.add(task)
        task.add_done_callback(app.background.discard)
    return result


async def _run_quietly(callback: Callable[[], Awaitable[None]]) -> None:
    try:
        await callback()
    except Exception:  # noqa: BLE001
        logger.exception("background follow-up failed")
