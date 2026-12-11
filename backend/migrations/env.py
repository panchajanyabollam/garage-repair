"""Alembic environment. Runs as the `migrator` role (owner of all tables).

Expand/contract only: a migration must never break the previous app version (spec 19).
"""

from __future__ import annotations

import asyncio
import re
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import app.core.models  # noqa: F401  (registers tables)
from app.core.db.base import Base
from app.settings import get_settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
PARTITION_CHILD = re.compile(r"_(p\d{6}|default)$")


def include_object(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
    """Monthly partitions are created by ensure_monthly_partitions(), not by models."""
    if type_ == "table" and reflected and compare_to is None and name and PARTITION_CHILD.search(name):
        return False
    table = getattr(obj, "table", None)
    return not (table is not None and reflected and PARTITION_CHILD.search(table.name))


def _url() -> str:
    return config.attributes.get("url") or get_settings().DATABASE_MIGRATOR_URL


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
