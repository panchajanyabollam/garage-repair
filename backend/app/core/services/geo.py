"""Service-area checks (BUILD_SPEC 8.2 `check_service_area`).

Phase 3 matches on postal code and city from the tenant's `service_area` JSON
(`zips`, `cities`; falls back to the business address city). Geocoding and radius checks arrive with the
Maps adapter (spec 12.5); until then an address with neither zip nor city is "unknown", and the agent
proceeds as if in area.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AreaCheck:
    in_area: bool | None  # None = can't tell from what we have
    reason: str


def _norm(s: object) -> str:
    return " ".join(str(s).split()).casefold()


def check_service_area(
    service_area: dict[str, Any], business_address: dict[str, Any] | None, address: dict[str, Any]
) -> AreaCheck:
    postal = address.get("postal_code") or address.get("zip")
    zips = [str(z) for z in service_area.get("zips") or []]
    if postal and zips:
        ok = str(postal).strip()[:5] in zips
        return AreaCheck(ok, "zip in service area" if ok else "zip outside service area")
    city = address.get("city")
    cities = list(service_area.get("cities") or [])
    if not cities and business_address and business_address.get("city"):
        cities = [business_address["city"]]
    if city and cities:
        ok = _norm(city) in {_norm(c) for c in cities}
        return AreaCheck(ok, "city in service area" if ok else "city outside service area")
    return AreaCheck(None, "not enough address detail to check; proceed")
