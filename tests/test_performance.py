"""Guards against N+1 queries and checks the latency budgets from the design."""

import statistics
import time

from sqlalchemy import event

from app.db.session import get_engine
from tests.conftest import CHI, DAY_X, utc


class QueryCounter:
    """Counts SQL statements the ORM sends to the database for one DB path."""

    def __init__(self, path):
        self.path, self.count = path, 0

    def install(self):
        self.engine = get_engine(self.path)
        event.listen(self.engine, "before_cursor_execute", self._tick)
        return self

    def _tick(self, conn, cursor, statement, *args):
        if not statement.startswith(("PRAGMA", "BEGIN")):
            self.count += 1

    def uninstall(self):
        event.remove(self.engine, "before_cursor_execute", self._tick)


async def test_availability_uses_constant_number_of_queries(client, app):
    await app.state.container.queue.join()  # startup recovery must be idle
    qc = QueryCounter(app.state.container.db_path).install()
    try:
        params = {"dealershipId": "d2", "serviceTypeId": "st-oil", "date": DAY_X}
        await client.get("/api/v1/availability", params=params)  # warms ref cache
        qc.count = 0
        r = await client.get("/api/v1/availability", params=params)
        assert len(r.json()["slots"]) > 20  # many slots, still a fixed query count
        assert qc.count == 3  # bays, shifts, busy appointments
    finally:
        qc.uninstall()


async def test_hold_uses_constant_number_of_queries(client, app):
    await app.state.container.queue.join()
    qc = QueryCounter(app.state.container.db_path).install()
    try:
        body = {
            "dealership_id": "d1",
            "service_type_id": "st-oil",
            "start_time": utc("2026-12-01T08:00", CHI),
        }
        await client.post("/api/v1/holds", headers={"X-Client-Id": "warm"}, json=body)
        qc.count = 0
        r = await client.post("/api/v1/holds", headers={"X-Client-Id": "u2"}, json=body)
        assert r.status_code == 201
        assert qc.count == 3
    finally:
        qc.uninstall()


async def test_latency_budgets(client):
    params = {"dealershipId": "d1", "serviceTypeId": "st-brake", "date": DAY_X}
    avail, holds = [], []
    for i in range(30):
        t = time.perf_counter()
        await client.get("/api/v1/availability", params=params)
        avail.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        await client.post(
            "/api/v1/holds",
            headers={"X-Client-Id": f"lat-{i}"},
            json={
                "dealership_id": "d2",
                "service_type_id": "st-tire",
                "start_time": utc("2026-12-01T09:00", "-05:00"),
            },
        )
        holds.append((time.perf_counter() - t) * 1000)
    p95 = lambda xs: sorted(xs)[int(len(xs) * 0.95) - 1]  # noqa: E731
    assert p95(avail) < 100, statistics.mean(avail)
    assert p95(holds) < 50, statistics.mean(holds)
