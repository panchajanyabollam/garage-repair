"""The agent's only way to read or change tenant data: HTTP calls to `/v1/agent/*` (BUILD_SPEC 2.1, 8.2).

Each call carries a short-lived service token scoped to one tenant (scope "agent"). Mutations carry an
`Idempotency-Key` derived from the conversation and the arguments, so a retried tool call never double
books.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import httpx

from app.core.auth.service_tokens import issue_service_token
from app.settings import Settings


class CoreError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class CoreClient:
    def __init__(
        self,
        settings: Settings,
        tenant_id: uuid.UUID,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.settings = settings
        self.tenant_id = tenant_id
        self._http = httpx.AsyncClient(
            base_url=base_url or settings.CORE_API_URL, transport=transport, timeout=timeout_s
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _headers(self, idem: str | None = None) -> dict[str, str]:
        token = issue_service_token(self.settings, self.tenant_id, "agent", {"agent"})
        h = {"authorization": f"Bearer {token}"}
        if idem:
            h["idempotency-key"] = idem
        return h

    async def _call(self, method: str, path: str, body: Any = None, idem: str | None = None) -> Any:
        r = await self._http.request(method, f"/v1/agent{path}", json=body, headers=self._headers(idem))
        if r.status_code >= 400:
            try:
                data = r.json()
            except ValueError:
                data = {}
            err = data.get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                raise CoreError(r.status_code, str(err.get("code", "error")), str(err.get("message", "")))
            detail = data.get("detail") if isinstance(data, dict) else None
            raise CoreError(
                r.status_code, "invalid" if detail else "error", json.dumps(detail or r.text)[:500]
            )
        return r.json()

    @staticmethod
    def idem_key(conversation_id: str, tool: str, args: dict[str, Any]) -> str:
        digest = hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()[:24]
        return f"{conversation_id}:{tool}:{digest}"

    async def context(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("GET", "/context")
        return out

    async def start_conversation(self, channel: str, phone: str | None, config_version: str | None) -> Any:
        return await self._call(
            "POST", "/conversations", {"channel": channel, "phone": phone, "config_version": config_version}
        )

    async def add_turn(self, conversation_id: str, role: str, text: str, meta: dict[str, Any]) -> Any:
        return await self._call(
            "POST", f"/conversations/{conversation_id}/turns", {"role": role, "text": text, "meta": meta}
        )

    async def close_conversation(self, conversation_id: str, body: dict[str, Any]) -> Any:
        return await self._call("POST", f"/conversations/{conversation_id}/close", body)

    async def record_usage(self, body: dict[str, Any]) -> Any:
        return await self._call("POST", "/usage", body)

    async def post(self, path: str, body: dict[str, Any], idem: str | None = None) -> Any:
        return await self._call("POST", path, body, idem)

    async def get(self, path: str) -> Any:
        return await self._call("GET", path)
