"""HTTP client for the core API. The agent's only way to read or change data."""

from __future__ import annotations

import httpx

from ..config import get_settings

_inprocess_app = None


def make_http(base_url: str | None = None) -> httpx.AsyncClient:
    """Client for the core API.

    With CORE_URL set, talk to a separately running core over the network.
    Without it, mount the core app in-process (no server needed on a laptop);
    the agent still goes through HTTP semantics, so nothing changes when the
    core moves to its own service.
    """
    global _inprocess_app
    url = base_url if base_url is not None else get_settings().core_url
    if url:
        return httpx.AsyncClient(base_url=url, timeout=15)
    if _inprocess_app is None:
        from ..core.api import create_app
        _inprocess_app = create_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=_inprocess_app),
                             base_url="http://core", timeout=15)


class CoreError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class CoreClient:
    def __init__(self, tenant_id: str, http: httpx.AsyncClient):
        self.tenant_id, self.http = tenant_id, http

    async def _req(self, method: str, path: str, **kw):
        r = await self.http.request(method, f"/v1/tenants/{self.tenant_id}{path}", **kw)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise CoreError(r.status_code, str(detail))
        return r.json()

    async def context(self):
        return await self._req("GET", "/context")

    async def availability(self, urgency: str, preferred_date: str | None = None):
        params = {"urgency": urgency}
        if preferred_date:
            params["preferred_date"] = preferred_date
        return await self._req("GET", "/availability", params=params)

    async def create_booking(self, **body):
        return await self._req("POST", "/bookings", json=body)

    async def create_callback(self, **body):
        return await self._req("POST", "/callbacks", json=body)

    async def transfer(self, **body):
        return await self._req("POST", "/transfers", json=body)

    async def start_call(self, channel: str, caller_number: str = "", provider_call_id: str = ""):
        r = await self._req("POST", "/calls", json={"channel": channel, "caller_number": caller_number,
                                                   "provider_call_id": provider_call_id})
        return r["call_id"]

    async def update_call(self, call_id: str, **body):
        return await self._req("PATCH", f"/calls/{call_id}", json=body)
