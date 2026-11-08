"""Semantic memory: Vertex AI embeddings for nodes, facts and episodes.

Embedding never blocks a write. Tools queue a follow-up that runs after their transaction
commits, and `backfill` catches anything that was missed.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from .config import Settings
from .db import vec

if TYPE_CHECKING:
    from .state import AppState

logger = logging.getLogger("brain")


class Embedder:
    def __init__(self, settings: Settings, client: Any | None) -> None:
        self._settings = settings
        self._client = client
        self.chars_embedded = 0

    @property
    def enabled(self) -> bool:
        return self._client is not None

    async def embed(self, text: str, timeout: float = 8.0) -> list[float] | None:
        if not self.enabled or not text.strip():
            return None
        from google.genai import types

        try:
            response = await asyncio.wait_for(
                self._client.aio.models.embed_content(
                    model=self._settings.embedding_model,
                    contents=text[:6000],
                    config=types.EmbedContentConfig(output_dimensionality=self._settings.embedding_dims),
                ),
                timeout=timeout,
            )
            self.chars_embedded += len(text)
            values = list(response.embeddings[0].values)
            return values if len(values) == self._settings.embedding_dims else None
        except Exception as e:  # noqa: BLE001
            logger.warning("embedding failed (%s): %s", type(e).__name__, str(e)[:200])
            return None

    async def embed_many(self, texts: list[str], timeout: float = 20.0) -> list[list[float] | None]:
        return list(await asyncio.gather(*(self.embed(t, timeout) for t in texts)))


async def entity_text(conn: Any, entity_id: UUID | str) -> str | None:
    """What a node 'means', in words: its kind, names, properties and neighbours."""
    e = await conn.fetchrow("select kind, name, aliases, attributes from entities where id = $1", entity_id)
    if e is None:
        return None
    parts = [f"{e['kind']}: {e['name']}"]
    if e["aliases"]:
        parts.append("also called " + ", ".join(e["aliases"]))
    for k, v in (e["attributes"] or {}).items():
        parts.append(f"{k}: {v}")
    facts = await conn.fetch(
        "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null limit 30",
        entity_id,
    )
    parts += [f"{f['predicate'].replace('_', ' ')}: {f['object_value']}" for f in facts]
    edges = await conn.fetch(
        "select e.relation, e.from_entity_id, a.name as from_name, b.name as to_name"
        " from edges e join entities a on a.id = e.from_entity_id join entities b on b.id = e.to_entity_id"
        " where e.valid_to is null and (e.from_entity_id = $1 or e.to_entity_id = $1) limit 30",
        entity_id,
    )
    parts += [f"{r['from_name']} {r['relation'].replace('_', ' ')} {r['to_name']}" for r in edges]
    return ". ".join(parts)


async def embed_entities(app: "AppState", seller_id: UUID | str, entity_ids: list[str]) -> None:
    if not app.embedder.enabled or not entity_ids:
        return
    async with app.db.seller_tx(seller_id) as conn:
        texts = [(eid, await entity_text(conn, eid)) for eid in entity_ids]
    texts = [(eid, t) for eid, t in texts if t]
    vectors = await app.embedder.embed_many([t for _, t in texts])
    async with app.db.seller_tx(seller_id) as conn:
        for (eid, _), vector in zip(texts, vectors):
            if vector:
                await conn.execute("update entities set embedding = $2::text::vector where id = $1", eid, vec(vector))


async def embed_facts(app: "AppState", seller_id: UUID | str, fact_ids: list[str]) -> None:
    if not app.embedder.enabled or not fact_ids:
        return
    async with app.db.seller_tx(seller_id) as conn:
        rows = await conn.fetch(
            "select f.id, e.name, f.predicate, f.object_value from facts f"
            " join entities e on e.id = f.subject_entity_id where f.id = any($1::uuid[])",
            fact_ids,
        )
    texts = [f"{r['name']}: {r['predicate'].replace('_', ' ')} is {r['object_value']}" for r in rows]
    vectors = await app.embedder.embed_many(texts)
    async with app.db.seller_tx(seller_id) as conn:
        for r, vector in zip(rows, vectors):
            if vector:
                await conn.execute("update facts set embedding = $2::text::vector where id = $1", r["id"], vec(vector))


async def embed_episode(app: "AppState", seller_id: UUID | str, episode_id: str) -> None:
    if not app.embedder.enabled:
        return
    async with app.db.seller_tx(seller_id) as conn:
        summary = await conn.fetchval("select summary from episodes where id = $1", episode_id)
    vector = await app.embedder.embed(summary or "")
    if vector:
        async with app.db.seller_tx(seller_id) as conn:
            await conn.execute("update episodes set embedding = $2::text::vector where id = $1", episode_id, vec(vector))


async def backfill(app: "AppState", seller_id: UUID | str, limit: int = 40) -> dict[str, int]:
    """Embed whatever is still missing an embedding."""
    if not app.embedder.enabled:
        return {"entities": 0, "facts": 0, "episodes": 0}
    async with app.db.seller_tx(seller_id) as conn:
        ents = [str(r["id"]) for r in await conn.fetch(
            "select id from entities where embedding is null and status = 'active' limit $1", limit)]
        facts = [str(r["id"]) for r in await conn.fetch(
            "select id from facts where embedding is null and valid_to is null limit $1", limit)]
        eps = [str(r["id"]) for r in await conn.fetch(
            "select id from episodes where embedding is null limit $1", limit)]
    await embed_entities(app, seller_id, ents)
    await embed_facts(app, seller_id, facts)
    for ep in eps:
        await embed_episode(app, seller_id, ep)
    return {"entities": len(ents), "facts": len(facts), "episodes": len(eps)}
