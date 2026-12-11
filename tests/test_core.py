"""Core API: calendar, booking capacity, tenant isolation, transfer fallback."""

from receptionist.core.seed import DEMO_TENANT

BOOKING = dict(customer_name="Ann", phone="5551234", address="1 Main St", job_type="opener_repair",
               problem_description="opener dead", urgency="routine")


async def test_availability_and_capacity(http, tenant):
    r = await http.get(f"/v1/tenants/{tenant}/availability", params={"urgency": "routine"})
    windows = r.json()["windows"]
    assert windows, "demo tenant should have open windows"
    first = windows[0]["window_start"]
    for _ in range(DEMO_TENANT["crews"]):  # two crews -> two jobs per window
        r = await http.post(f"/v1/tenants/{tenant}/bookings", json={**BOOKING, "window_start": first})
        assert r.status_code == 201, r.text
    r = await http.post(f"/v1/tenants/{tenant}/bookings", json={**BOOKING, "window_start": first})
    assert r.status_code == 409
    r = await http.get(f"/v1/tenants/{tenant}/availability", params={"urgency": "routine"})
    assert first not in [w["window_start"] for w in r.json()["windows"]]


async def test_unknown_job_type_and_bad_window(http, tenant):
    w = (await http.get(f"/v1/tenants/{tenant}/availability")).json()["windows"][0]["window_start"]
    r = await http.post(f"/v1/tenants/{tenant}/bookings", json={**BOOKING, "job_type": "spaceship", "window_start": w})
    assert r.json()["job_type"] == "other"
    r = await http.post(f"/v1/tenants/{tenant}/bookings", json={**BOOKING, "window_start": "2030-01-01T03:17:00-06:00"})
    assert r.status_code == 422


async def test_tenant_isolation(http, tenant):
    other = {**DEMO_TENANT, "id": "other-co", "phone_number": "+15559999999"}
    assert (await http.post("/v1/tenants", json=other)).status_code == 201
    w = (await http.get(f"/v1/tenants/{tenant}/availability")).json()["windows"][0]["window_start"]
    await http.post(f"/v1/tenants/{tenant}/bookings", json={**BOOKING, "window_start": w})
    call_id = (await http.post(f"/v1/tenants/{tenant}/calls", json={"channel": "text"})).json()["call_id"]

    assert (await http.get("/v1/tenants/other-co/bookings")).json() == []
    assert (await http.get(f"/v1/tenants/other-co/calls/{call_id}")).status_code == 404
    assert (await http.patch(f"/v1/tenants/other-co/calls/{call_id}", json={"summary": "x"})).status_code == 404
    assert (await http.get("/v1/tenants/by-number/+15559999999")).json() == {"id": "other-co"}


async def test_transfer_requires_on_call(http, tenant):
    r = await http.post(f"/v1/tenants/{tenant}/transfers", json={"reason": "car trapped"})
    assert r.json()["technician_name"] == "Dave Miller"
    other = {**DEMO_TENANT, "id": "solo", "phone_number": "+15558888888"}
    await http.post("/v1/tenants", json=other)  # no technicians
    r = await http.post("/v1/tenants/solo/transfers", json={"reason": "car trapped"})
    assert r.status_code == 409 and "callback" in r.json()["detail"]
