"""db-bootstrap (RDS role setup) is idempotent against a real Postgres: roles exist -> altered in place."""

from __future__ import annotations

from pydantic import SecretStr

from app.core.db.bootstrap import bootstrap


async def test_bootstrap_is_idempotent(live_settings):
    master = live_settings.DATABASE_MIGRATOR_URL.replace("migrator:migrator", "postgres:postgres")
    s = live_settings.model_copy(update={"DATABASE_MASTER_URL": SecretStr(master)})
    first = await bootstrap(s)
    assert first == ["altered migrator", "altered app_user", "altered admin_user"]
    assert await bootstrap(s) == first
