"""Retell webhook signatures (docs: features/secure-webhook).

Header `X-Retell-Signature: v={unix_ms},d={hex}` where hex = HMAC-SHA256(api_key, raw_body + str(unix_ms)).
Reject anything older or newer than 5 minutes. Always verify the raw bytes, never re-serialized JSON.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time

MAX_SKEW_MS = 5 * 60 * 1000
_HEADER = re.compile(r"v=(\d+),d=([0-9a-fA-F]+)")


def sign(raw_body: bytes, api_key: str, now_ms: int | None = None) -> str:
    ts = str(now_ms if now_ms is not None else int(time.time() * 1000))
    digest = hmac.new(api_key.encode(), raw_body + ts.encode(), hashlib.sha256).hexdigest()
    return f"v={ts},d={digest}"


def verify(raw_body: bytes, api_key: str, header: str | None, now_ms: int | None = None) -> bool:
    if not header or not api_key:
        return False
    m = _HEADER.fullmatch(header.strip())
    if m is None:
        return False
    ts, digest = m.group(1), m.group(2).lower()
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    if abs(now - int(ts)) > MAX_SKEW_MS:
        return False
    expected = hmac.new(api_key.encode(), raw_body + ts.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, digest)
