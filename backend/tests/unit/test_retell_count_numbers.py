"""HttpRetellAPI.count_phone_numbers follows Retell's pagination (GET /v2/list-phone-numbers)."""

from __future__ import annotations

import httpx

from app.integrations.telephony.retell_api import HttpRetellAPI


async def test_count_follows_pages():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.method == "GET" and request.url.path == "/v2/list-phone-numbers"
        if "pagination_key" not in request.url.params:
            return httpx.Response(
                200, json={"items": [{"phone_number": "+1"}] * 2, "has_more": True, "pagination_key": "k2"}
            )
        return httpx.Response(200, json={"items": [{"phone_number": "+2"}], "has_more": False})

    api = HttpRetellAPI("key_dummy", base_url="https://retell.test", transport=httpx.MockTransport(handler))
    assert await api.count_phone_numbers() == 3
    assert "pagination_key=k2" in seen[1]
    await api.aclose()
