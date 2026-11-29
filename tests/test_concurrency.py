import asyncio

import pytest
from sqlalchemy import func, select, text

from app.db.models import Appointment
from app.db.session import session_scope
from tests.conftest import NYC, utc

pytestmark = pytest.mark.concurrency

OVERLAP = text("""SELECT COUNT(*) FROM appointments a JOIN appointments b
  ON a.id < b.id AND a.status='CONFIRMED' AND b.status='CONFIRMED'
 AND a.start_time < b.end_time AND b.start_time < a.end_time
 AND (a.bay_id = b.bay_id OR a.technician_id = b.technician_id)""")


def _body(token, dealer, svc, local, off, n):
    return {
        "hold_token": token,
        "customer_id": f"c{n}",
        "vehicle_id": f"v{n}",
        "dealership_id": dealer,
        "service_type_id": svc,
        "start_time": utc(local, off),
    }


async def _flow(client, n, dealer, svc, local, off):
    h = {"X-Client-Id": f"user-{n}"}
    r = await client.post(
        "/api/v1/holds",
        headers=h,
        json={"dealership_id": dealer, "service_type_id": svc, "start_time": utc(local, off)},
    )
    if r.status_code != 201:
        return r.status_code, None
    r = await client.post(
        "/api/v1/appointments",
        headers=h,
        json=_body(r.json()["hold_token"], dealer, svc, local, off, n),
    )
    return 202, r.json()["booking_id"]


async def test_parallel_flows_never_exceed_capacity(client, app):
    # d2 oil change at 08:00 has capacity exactly 2 (2 lifts, Evan + Gus).
    results = await asyncio.gather(
        *(_flow(client, n, "d2", "st-oil", "2026-12-01T08:00", NYC) for n in range(12))
    )
    assert sum(1 for code, _ in results if code == 202) == 2
    assert sum(1 for code, _ in results if code == 409) == 10
    await app.state.container.queue.join()
    with session_scope(app.state.container.db_path) as session:
        confirmed = session.scalar(
            select(func.count()).where(
                Appointment.dealership_id == "d2", Appointment.status == "CONFIRMED"
            )
        )
        assert confirmed == 2
        assert session.scalar(OVERLAP) == 0


async def test_saga_serializes_competing_bookings_without_double_assignment(client, app):
    # Bypass the hold gate: 6 PROCESSING rows for the single diagnostic bay/tech of d2.
    c = app.state.container
    with session_scope(c.db_path, write=True) as session:
        session.add_all(
            Appointment(
                id=f"race-{n}",
                idempotency_key=f"race-key-{n}",
                customer_id="c",
                vehicle_id="v",
                dealership_id="d2",
                service_type_id="st-diag",
                start_time="2026-12-01T15:00:00Z",
                end_time="2026-12-01T16:00:00Z",
                status="PROCESSING",
                created_at="t",
                updated_at="t",
            )
            for n in range(6)
        )
    for n in range(6):
        c.queue.publish(
            "d2", {"booking_id": f"race-{n}", "hold_token": f"race-key-{n}", "dealership_id": "d2"}
        )
    await c.queue.join()
    with session_scope(c.db_path) as session:
        rows = session.execute(
            select(Appointment.status, func.count())
            .where(Appointment.id.like("race-%"))
            .group_by(Appointment.status)
        ).all()
        assert {r[0]: r[1] for r in rows} == {"CONFIRMED": 1, "FAILED": 5}
        assert session.scalar(OVERLAP) == 0
