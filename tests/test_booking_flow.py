from sqlalchemy import func, select

from app.db.models import Appointment
from app.db.session import session_scope
from tests.conftest import CHI, NYC, utc

H = {"X-Client-Id": "u1"}


async def hold(client, dealer, svc, local, off, client_id="u1"):
    return await client.post(
        "/api/v1/holds",
        headers={"X-Client-Id": client_id},
        json={"dealership_id": dealer, "service_type_id": svc, "start_time": utc(local, off)},
    )


def book_body(token, dealer, svc, local, off):
    return {
        "hold_token": token,
        "customer_id": "c1",
        "vehicle_id": "v1",
        "dealership_id": dealer,
        "service_type_id": svc,
        "start_time": utc(local, off),
    }


async def test_hold_book_poll_confirmed(client, app):
    r = await hold(client, "d1", "st-diag", "2026-12-01T14:00", CHI)
    assert r.status_code == 201 and r.json()["expires_in"] == 600
    token = r.json()["hold_token"]

    r = await client.post(
        "/api/v1/appointments",
        headers=H,
        json=book_body(token, "d1", "st-diag", "2026-12-01T14:00", CHI),
    )
    assert r.status_code == 202
    booking_id = r.json()["booking_id"]
    await app.state.container.queue.join()

    r = await client.get(f"/api/v1/appointments/{booking_id}/status")
    assert r.json() == {
        "booking_id": booking_id,
        "status": "CONFIRMED",
        "technician_name": "Carlos",
        "bay_number": "B3",
    }
    # The hold is released and the DB now blocks the slot.
    assert await app.state.container.hold_store.get(token) is None
    r = await client.get(
        "/api/v1/availability",
        params={"dealershipId": "d1", "serviceTypeId": "st-diag", "date": "2026-12-01"},
    )
    assert "14:00" not in r.json()["slots"]


async def test_status_falls_back_to_db_after_ttl(client, app, clock):
    token = (await hold(client, "d2", "st-oil", "2026-12-01T08:00", NYC)).json()["hold_token"]
    r = await client.post(
        "/api/v1/appointments",
        headers=H,
        json=book_body(token, "d2", "st-oil", "2026-12-01T08:00", NYC),
    )
    booking_id = r.json()["booking_id"]
    await app.state.container.queue.join()
    clock.advance(seconds=120)  # status cache entry (60 s) is gone
    r = await client.get(f"/api/v1/appointments/{booking_id}/status")
    assert r.json()["status"] == "CONFIRMED" and r.json()["bay_number"] == "B1"
    assert (await client.get("/api/v1/appointments/missing/status")).status_code == 404


async def test_expired_hold_gives_410_and_slot_is_freed(client, clock):
    token = (await hold(client, "d1", "st-diag", "2026-12-01T14:00", CHI)).json()["hold_token"]
    clock.advance(seconds=601)
    r = await client.post(
        "/api/v1/appointments",
        headers=H,
        json=book_body(token, "d1", "st-diag", "2026-12-01T14:00", CHI),
    )
    assert r.status_code == 410 and r.json()["error"]["code"] == "HOLD_EXPIRED"
    assert (await hold(client, "d1", "st-diag", "2026-12-01T14:00", CHI, "u2")).status_code == 201


async def test_duplicate_submit_is_idempotent(client, app):
    token = (await hold(client, "d1", "st-diag", "2026-12-01T10:00", CHI)).json()["hold_token"]
    body = book_body(token, "d1", "st-diag", "2026-12-01T10:00", CHI)
    ids = {
        (await client.post("/api/v1/appointments", headers=H, json=body)).json()["booking_id"]
        for _ in range(3)
    }
    assert len(ids) == 1
    await app.state.container.queue.join()
    # Resubmit after the Saga consumed the hold: still the same booking.
    again = await client.post("/api/v1/appointments", headers=H, json=body)
    assert again.status_code == 202 and again.json()["booking_id"] in ids
    with session_scope(app.state.container.db_path) as session:
        count = select(func.count()).where(Appointment.idempotency_key == token)
        assert session.scalar(count) == 1


async def test_hold_mismatch_and_auth(client):
    token = (await hold(client, "d1", "st-diag", "2026-12-01T10:00", CHI)).json()["hold_token"]
    r = await client.post(
        "/api/v1/appointments",
        headers=H,
        json=book_body(token, "d1", "st-diag", "2026-12-01T11:00", CHI),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "HOLD_MISMATCH"
    r = await client.post(
        "/api/v1/appointments",
        headers={"X-Client-Id": "other"},
        json=book_body(token, "d1", "st-diag", "2026-12-01T10:00", CHI),
    )
    assert r.status_code == 409
    r = await client.post(
        "/api/v1/holds",
        json={
            "dealership_id": "d1",
            "service_type_id": "st-diag",
            "start_time": utc("2026-12-01T10:00", CHI),
        },
    )
    assert r.status_code == 401


async def test_new_hold_replaces_clients_previous_hold(client, app):
    t1 = (await hold(client, "d1", "st-diag", "2026-12-01T10:00", CHI)).json()["hold_token"]
    t2 = (await hold(client, "d1", "st-diag", "2026-12-01T10:00", CHI)).json()["hold_token"]
    store = app.state.container.hold_store
    assert t1 != t2
    assert await store.get(t1) is None and await store.get(t2) is not None
    r = await client.get(
        "/api/v1/availability",
        params={"dealershipId": "d1", "serviceTypeId": "st-diag", "date": "2026-12-01"},
    )
    assert "10:00" not in r.json()["slots"]


async def test_hold_validation(client):
    assert (await hold(client, "d1", "st-diag", "2026-12-01T10:15", CHI)).status_code == 422
    assert (await hold(client, "d1", "st-diag", "2026-12-01T20:00", CHI)).status_code == 422
    assert (await hold(client, "d1", "st-diag", "2026-12-01T16:30", CHI)).status_code == 422
    assert (await hold(client, "d1", "st-diag", "2026-11-01T10:00", CHI)).status_code == 422
    assert (await hold(client, "nope", "st-diag", "2026-12-01T10:00", CHI)).status_code == 404
    assert (await hold(client, "d1", "st-diag", "2026-12-01T13:00", CHI)).status_code == 409


async def test_saga_fails_when_capacity_was_taken_meanwhile(client, app):
    token = (await hold(client, "d1", "st-diag", "2026-12-01T15:00", CHI)).json()["hold_token"]
    with session_scope(app.state.container.db_path, write=True) as session:
        session.add(  # another booking lands on the only diagnostic bay behind the hold's back
            Appointment(
                id="x",
                idempotency_key="x-key",
                customer_id="c",
                vehicle_id="v",
                dealership_id="d1",
                service_type_id="st-diag",
                bay_id="d1-b3",
                technician_id="d1-carlos",
                start_time="2026-12-01T21:00:00Z",
                end_time="2026-12-01T22:00:00Z",
                status="CONFIRMED",
                created_at="t",
                updated_at="t",
            )
        )
    r = await client.post(
        "/api/v1/appointments",
        headers=H,
        json=book_body(token, "d1", "st-diag", "2026-12-01T15:00", CHI),
    )
    bid = r.json()["booking_id"]
    await app.state.container.queue.join()
    r = await client.get(f"/api/v1/appointments/{bid}/status")
    assert r.json() == {"booking_id": bid, "status": "FAILED", "reason": "NO_RESOURCES"}
    assert await app.state.container.hold_store.get(token) is None


async def test_recovery_reprocesses_processing_rows(client, app):
    # Startup already re-published seed appt-6 (tire rotation, left PROCESSING).
    await app.state.container.queue.join()
    r = await client.get("/api/v1/appointments/appt-6/status")
    assert r.json()["status"] == "CONFIRMED" and r.json()["technician_name"] == "Ana"
