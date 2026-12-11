from __future__ import annotations

import time
import uuid

import jwt
import pytest
from fastapi import HTTPException

from app.core.auth.service_tokens import issue_service_token, verify_service_token
from app.core.events.types import EventType, queues_for
from app.core.services.idempotency import request_hash


def test_roundtrip(settings):
    tid = uuid.uuid4()
    ident = verify_service_token(settings, issue_service_token(settings, tid, "agent:call_1", {"agent"}))
    assert ident.tenant_id == tid and ident.subject == "agent:call_1" and ident.scopes == {"agent"}


def test_expired_token_rejected(settings):
    token = issue_service_token(settings, uuid.uuid4(), "agent", {"agent"}, ttl_s=1)
    claims = jwt.decode(token, options={"verify_signature": False})
    claims["exp"] = int(time.time()) - 5
    expired = jwt.encode(claims, settings.SERVICE_TOKEN_SECRET.get_secret_value(), algorithm="HS256")
    with pytest.raises(HTTPException) as e:
        verify_service_token(settings, expired)
    assert e.value.status_code == 401


def test_forged_and_wrong_audience_rejected(settings):
    good = issue_service_token(settings, uuid.uuid4(), "agent", {"agent"})
    claims = jwt.decode(good, options={"verify_signature": False})
    for token in (
        jwt.encode(claims, "not-the-secret-but-long-enough-0123456789", algorithm="HS256"),
        jwt.encode(
            {**claims, "aud": "other"}, settings.SERVICE_TOKEN_SECRET.get_secret_value(), algorithm="HS256"
        ),
        "garbage",
    ):
        with pytest.raises(HTTPException):
            verify_service_token(settings, token)


def test_unknown_scope_refused(settings):
    with pytest.raises(ValueError, match="unknown scopes"):
        issue_service_token(settings, uuid.uuid4(), "x", {"admin"})


def test_event_routes():
    assert "notifier" in queues_for(EventType.BOOKING_CREATED.value)
    assert queues_for("nope.unknown") == ()


def test_request_hash_is_order_independent():
    assert request_hash("POST", "/v1/x", {"a": 1, "b": 2}) == request_hash("POST", "/v1/x", {"b": 2, "a": 1})
    assert request_hash("POST", "/v1/x", {"a": 1}) != request_hash("POST", "/v1/y", {"a": 1})


def test_dev_service_token_secret_refused_when_deployed() -> None:
    import pytest
    from pydantic import ValidationError

    from app.settings import Settings

    with pytest.raises(ValidationError):
        Settings(ENV="production", _env_file=None)
    ok = Settings(ENV="production", SERVICE_TOKEN_SECRET="x" * 40, _env_file=None)
    assert ok.is_deployed
