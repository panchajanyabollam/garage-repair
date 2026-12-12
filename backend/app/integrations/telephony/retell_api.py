"""Retell REST adapter (BUILD_SPEC 9.1, 9.2, 9.5, 9.7). Only the calls DoorDesk makes.

Docs checked 2026-12-11 (https://docs.retellai.com/llms.txt). Differences from the spec are in
docs/DECISIONS.md (e.g. numbers bind agents through `inbound_agents` weight lists, not `inbound_agent_id`).
The fake is `app.integrations.fakes.retell.FakeRetellAPI`.
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx

BASE_URL = "https://api.retellai.com"


class RetellAPIError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"retell {status}: {message}")
        self.status = status


class RetellAPI(Protocol):
    async def create_agent(self, body: dict[str, Any]) -> dict[str, Any]: ...
    async def update_agent(self, agent_id: str, body: dict[str, Any]) -> dict[str, Any]: ...
    async def create_retell_llm(self, body: dict[str, Any]) -> dict[str, Any]: ...
    async def update_retell_llm(self, llm_id: str, body: dict[str, Any]) -> dict[str, Any]: ...
    async def create_phone_number(self, body: dict[str, Any]) -> dict[str, Any]: ...
    async def update_phone_number(self, e164: str, body: dict[str, Any]) -> dict[str, Any]: ...
    async def delete_phone_number(self, e164: str) -> None: ...
    async def list_calls(self, body: dict[str, Any]) -> dict[str, Any]: ...
    async def get_call(self, call_id: str) -> dict[str, Any]: ...
    async def create_web_call(self, body: dict[str, Any]) -> dict[str, Any]: ...
    async def create_phone_call(self, body: dict[str, Any]) -> dict[str, Any]: ...
    async def create_sms_chat(self, body: dict[str, Any]) -> dict[str, Any]: ...
    async def list_voices(self) -> list[dict[str, Any]]: ...
    async def list_phone_numbers(self) -> list[dict[str, Any]]: ...
    async def count_phone_numbers(self) -> int: ...
    async def delete_agent(self, agent_id: str) -> None: ...
    async def delete_retell_llm(self, llm_id: str) -> None: ...
    async def aclose(self) -> None: ...


class HttpRetellAPI:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        timeout_s: float = 30.0,  # buying/listing numbers can take well over 10 s
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_s,
            transport=transport,
            headers={"authorization": f"Bearer {api_key}"},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        r = await self._http.request(method, path, json=body)
        if r.status_code >= 400:
            raise RetellAPIError(r.status_code, r.text[:300])
        return r.json() if r.content else None

    async def create_agent(self, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("POST", "/create-agent", body)
        return out

    async def update_agent(self, agent_id: str, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("PATCH", f"/update-agent/{agent_id}", body)
        return out

    async def create_retell_llm(self, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("POST", "/create-retell-llm", body)
        return out

    async def update_retell_llm(self, llm_id: str, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("PATCH", f"/update-retell-llm/{llm_id}", body)
        return out

    async def create_phone_number(self, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("POST", "/create-phone-number", body)
        return out

    async def update_phone_number(self, e164: str, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("PATCH", f"/update-phone-number/{e164}", body)
        return out

    async def delete_phone_number(self, e164: str) -> None:
        await self._req("DELETE", f"/delete-phone-number/{e164}")

    async def list_calls(self, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("POST", "/v3/list-calls", body)
        return out

    async def get_call(self, call_id: str) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("GET", f"/v1/get-call/{call_id}")
        return out

    async def create_web_call(self, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("POST", "/v3/create-web-call", body)
        return out

    async def create_phone_call(self, body: dict[str, Any]) -> dict[str, Any]:
        """Outbound call (docs: POST /v2/create-phone-call; Retell numbers dial US numbers only)."""
        out: dict[str, Any] = await self._req("POST", "/v2/create-phone-call", body)
        return out

    async def create_sms_chat(self, body: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self._req("POST", "/create-sms-chat", body)
        return out

    async def list_voices(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = await self._req("GET", "/list-voices")
        return out

    async def list_phone_numbers(self) -> list[dict[str, Any]]:
        """Every number on the Retell account (GET /v2/list-phone-numbers, paginated)."""
        items: list[dict[str, Any]] = []
        key = None
        while True:
            path = "/v2/list-phone-numbers?limit=1000" + (f"&pagination_key={key}" if key else "")
            page: dict[str, Any] = await self._req("GET", path)
            items += page.get("items") or []
            key = page.get("pagination_key")
            if not page.get("has_more") or not key:
                return items

    async def count_phone_numbers(self) -> int:
        return len(await self.list_phone_numbers())

    async def delete_agent(self, agent_id: str) -> None:
        await self._req("DELETE", f"/delete-agent/{agent_id}")

    async def delete_retell_llm(self, llm_id: str) -> None:
        await self._req("DELETE", f"/delete-retell-llm/{llm_id}")
