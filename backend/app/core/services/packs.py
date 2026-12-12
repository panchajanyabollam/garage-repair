"""Publishing vertical packs into `vertical_packs` (platform table, written via admin_user)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config.packs import VerticalPack, available_packs, load_pack_file
from app.core.models import VerticalPackRow


async def publish_pack(admin: AsyncSession, pack: VerticalPack) -> VerticalPackRow:
    """Insert or refresh a published pack version. Idempotent."""
    definition = pack.model_dump(mode="json")
    row = await admin.scalar(
        select(VerticalPackRow).where(
            VerticalPackRow.key == pack.key, VerticalPackRow.version == pack.version
        )
    )
    if row is None:
        row = VerticalPackRow(key=pack.key, version=pack.version, definition=definition)
        admin.add(row)
    row.definition = definition
    if row.status != "published":
        row.status = "published"
        row.published_at = datetime.now(UTC)
    await admin.flush()
    return row


async def publish_all_pack_files(admin: AsyncSession) -> list[tuple[str, int]]:
    published = available_packs()
    for key, version in published:
        await publish_pack(admin, load_pack_file(key, version))
    return published


async def get_pack_definition(session: AsyncSession, key: str, version: int) -> dict[str, Any]:
    row = await session.scalar(
        select(VerticalPackRow).where(
            VerticalPackRow.key == key,
            VerticalPackRow.version == version,
            VerticalPackRow.status == "published",
        )
    )
    if row is None:
        raise LookupError(f"vertical pack {key}/v{version} is not published")
    return row.definition
