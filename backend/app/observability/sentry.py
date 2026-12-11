"""Sentry hook. No-op unless SENTRY_DSN is set."""

from __future__ import annotations

from app.settings import Settings


def init_sentry(settings: Settings, component: str) -> bool:
    if not settings.SENTRY_DSN:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.ENV.value,
        release=settings.GIT_SHA,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
    )
    sentry_sdk.set_tag("component", component)
    return True
