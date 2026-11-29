from tests.conftest import CHI, DAY_X, utc


async def slots(client, dealer, svc, day=DAY_X):
    r = await client.get(
        "/api/v1/availability",
        params={"dealershipId": dealer, "serviceTypeId": svc, "date": day},
    )
    assert r.status_code == 200, r.text
    return r.json()["slots"]


def half_hours(a: int, b: int):
    """Slots from a:00 up to and including b:00 every 30 min."""
    out = []
    for m in range(a * 60, b * 60 + 1, 30):
        out.append(f"{m // 60:02d}:{m % 60:02d}")
    return out


async def test_d1_diagnostics_excludes_slots_overlapping_confirmed(client):
    got = await slots(client, "d1", "st-diag")
    assert got == half_hours(8, 12) + half_hours(14, 16)


async def test_d1_brake_slots(client):
    got = await slots(client, "d1", "st-brake")
    # 10:00 -> B1 + Ana free; 11:30 -> only Ana covers 12:00-13:00 (Binh has a lunch gap)
    assert "10:00" in got and "11:30" in got
    assert "15:30" in got and "16:00" not in got  # 16:00 + 90 min runs past close


async def test_d1_oil_at_busy_time_still_available(client):
    assert "09:00" in await slots(client, "d1", "st-oil")


async def test_closed_or_no_shift_days_are_empty(client):
    assert await slots(client, "d1", "st-oil", "2026-12-05") == []  # Sat: no technician shifts
    assert await slots(client, "d1", "st-oil", "2026-12-06") == []  # Sun: closed
    assert await slots(client, "d2", "st-oil", "2026-12-06") == []


async def test_d2_oil_half_shift_tech(client):
    got = await slots(client, "d2", "st-oil")
    assert "07:00" in got and "17:30" in got


async def test_availability_errors(client):
    r = await client.get(
        "/api/v1/availability",
        params={"dealershipId": "nope", "serviceTypeId": "st-oil", "date": DAY_X},
    )
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    r = await client.get(
        "/api/v1/availability",
        params={"dealershipId": "d1", "serviceTypeId": "st-oil", "date": "2020-01-01"},
    )
    assert r.status_code == 422
    r = await client.get("/api/v1/availability", params={"dealershipId": "d1"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_hold_removes_slot_from_availability(client):
    r = await client.post(
        "/api/v1/holds",
        headers={"X-Client-Id": "u1"},
        json={
            "dealership_id": "d1",
            "service_type_id": "st-diag",
            "start_time": utc("2026-12-01T14:00", CHI),
        },
    )
    assert r.status_code == 201
    got = await slots(client, "d1", "st-diag")
    assert "14:00" not in got and "14:30" not in got and "13:30" not in got
    assert "15:00" in got  # capacity 1 held only 14:00-15:00
    assert "08:00" in got
