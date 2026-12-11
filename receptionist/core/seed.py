"""Demo tenant: a two-crew garage door company. Idempotent."""

from __future__ import annotations

DEMO_TENANT = {
    "id": "acme-garage",
    "name": "Acme Garage Doors",
    "phone_number": "+15550100000",
    "timezone": "America/Chicago",
    "vertical_pack": "garage_doors",
    "service_area": "Springfield and towns within 25 miles",
    "business_hours": {
        "mon": ["07:00", "18:00"], "tue": ["07:00", "18:00"], "wed": ["07:00", "18:00"],
        "thu": ["07:00", "18:00"], "fri": ["07:00", "18:00"], "sat": ["08:00", "14:00"],
    },
    "crews": 2,
    "settings": {"business_shape": "team"},
}
DEMO_TECHS = [
    {"name": "Dave Miller", "phone": "+15550100001", "on_call": True},
    {"name": "Rosa Garcia", "phone": "+15550100002", "on_call": False},
]


async def seed(http) -> str:
    """`http` is an httpx.AsyncClient pointed at the core API."""
    r = await http.post("/v1/tenants", json=DEMO_TENANT)
    if r.status_code == 201:
        for tech in DEMO_TECHS:
            (await http.post(f"/v1/tenants/{DEMO_TENANT['id']}/technicians", json=tech)).raise_for_status()
    elif r.status_code != 409:
        r.raise_for_status()
    return DEMO_TENANT["id"]
