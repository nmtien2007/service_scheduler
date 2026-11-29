from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
import pytest_asyncio

from app.config import Settings
from app.db.migrate import migrate
from app.db.seed import seed
from app.db.session import close_all, session_scope
from app.main import create_app

BASE_DATE = date(2026, 12, 1)  # a Tuesday = "day X"
DAY_X = "2026-12-01"


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "test.db")
    yield path
    close_all(path)


@pytest.fixture
def seeded_db(db_path):
    migrate(db_path)
    with session_scope(db_path, write=True) as session:
        seed(session, base_date=BASE_DATE)
    return db_path


@pytest.fixture
def clock():
    return FakeClock()


@pytest_asyncio.fixture
async def app(seeded_db, clock):
    app = create_app(Settings(database_path=seeded_db, seed_on_startup=False), clock)
    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def utc(local_iso: str, offset: str) -> str:
    """'2026-12-01T14:00' + '-06:00' -> request-ready ISO string with offset."""
    return f"{local_iso}:00{offset}"


CHI = "-06:00"  # America/Chicago in December
NYC = "-05:00"  # America/New_York in December
