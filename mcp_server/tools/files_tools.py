"""Photos the owner keeps on purpose.

A photo sent in chat is read and dropped. The one exception is a product's picture: when the
owner asks for it to go on the price list, the channel hands the bytes to `file_put`, and the
product points at the stored file from then on. The customer's page shows it through a signed
link, the same way a shared list opens, so a picture cannot be reached by guessing and a link
to it says which business it belongs to.

These two tools are for channels, not for the model: the model only ever sees a file's id.
"""
from __future__ import annotations

import base64
from typing import Any

from pydantic import BaseModel, Field

from ..registry import SellerCtx, ToolProblem, tool
from ..sharing import sign
from ..util import sid

PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp"}
MOST_BYTES = 1_500_000           # after the page has shrunk it; a phone photo is 3 to 8 MB before
FILE_LIFE = 400 * 24 * 3600      # a picture link works at least as long as the longest list link


def file_path(sc: SellerCtx, file_id: Any) -> str:
    """The signed, same-origin path a page uses to show a stored picture."""
    return "/f/" + sign({"k": "file", "s": str(sc.seller_id), "f": str(file_id)}, sc.app.settings.share_secret,
                    life=FILE_LIFE, step=24 * 3600)      # the same link all day, so browsers can keep the picture


class FilePutArgs(BaseModel):
    kind: str = Field("product", pattern="^(product|business)$")
    mime: str = Field(description="image/jpeg, image/png or image/webp")
    data_b64: str = Field(description="The bytes, base64.", max_length=2 * MOST_BYTES)


@tool("file_put", model=FilePutArgs, scope="ops", kind="write",
      description="Channel use: keep a photo the owner asked to keep. Returns its id.")
async def file_put(sc: SellerCtx, a: FilePutArgs) -> dict[str, Any]:
    if a.mime not in PHOTO_TYPES:
        raise ToolProblem("invalid", "Use a JPG, PNG or WebP picture.")
    try:
        data = base64.b64decode(a.data_b64, validate=True)
    except ValueError as e:
        raise ToolProblem("invalid", "The picture did not arrive whole.") from e
    if len(data) < 200:
        raise ToolProblem("invalid", "That is too small to be a picture.")
    if len(data) > MOST_BYTES:
        raise ToolProblem("invalid", "Keep a picture under 1.5 MB.")
    # A photo kept for a proposal the owner then turned down points at nothing. Each new photo
    # sweeps those away, so nothing of theirs lingers that they did not ask to keep.
    await sc.conn.execute(
        "delete from files f where kind = 'product' and created_at < now() - interval '1 hour'"
        " and not exists (select 1 from items i where i.image_file_id = f.id or f.id = any(i.photos))")
    file_id = await sc.conn.fetchval(
        "insert into files (seller_id, kind, mime, bytes, size) values ($1, $2, $3, $4, $5) returning id",
        sc.seller_id, a.kind, a.mime, data, len(data))
    return {"status": "done", "file_id": sid(file_id), "size": len(data), "summary": f"Kept a {a.kind} photo"}


class FileGetArgs(BaseModel):
    file_id: str


@tool("file_get", model=FileGetArgs, scope="ops", kind="read", log=False,
      description="Channel use: a stored photo's bytes, for the page opened from its signed link.")
async def file_get(sc: SellerCtx, a: FileGetArgs) -> dict[str, Any]:
    row = await sc.conn.fetchrow(
        "select mime, bytes, name from files where id = $1 and (expires_at is null or expires_at > now())", a.file_id)
    if row is None:
        return {"status": "gone"}
    return {"status": "ok", "mime": row["mime"], "name": row["name"], "data_b64": base64.b64encode(row["bytes"]).decode()}


async def forget_if_unused(sc: SellerCtx, file_id: Any) -> None:
    """Remove a stored photo once nothing points at it (a product's older picture)."""
    if file_id:
        await sc.conn.execute(
            "delete from files f where id = $1 and not exists (select 1 from items i where i.image_file_id = f.id or f.id = any(i.photos))", file_id)
