"""Immutable reference data (dealerships, service types) cached in-process after first load,
so hot paths (availability, holds) never re-query it."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.db.models import Dealership, ServiceType


@dataclass(frozen=True)
class DealerRef:
    id: str
    name: str
    tz: ZoneInfo
    hours: dict


@dataclass(frozen=True)
class ServiceRef:
    id: str
    name: str
    duration_mins: int
    bay_type: str
    skill: str


def _load(session: Session, dealership_id: str, service_type_id: str):
    d = session.get(Dealership, dealership_id)
    s = session.get(ServiceType, service_type_id)
    dealer = DealerRef(d.id, d.name, ZoneInfo(d.timezone), d.working_hours) if d else None
    service = (
        ServiceRef(s.id, s.name, s.duration_mins, s.required_bay_type, s.required_skill)
        if s
        else None
    )
    return dealer, service


class RefCache:
    def __init__(self, run: Callable[..., Awaitable]):
        self._run = run
        self._dealers: dict[str, DealerRef] = {}
        self._services: dict[str, ServiceRef] = {}

    async def get(self, dealership_id: str, service_type_id: str):
        d = self._dealers.get(dealership_id)
        s = self._services.get(service_type_id)
        if d is None or s is None:
            d, s = await self._run(_load, dealership_id, service_type_id)
            if d:
                self._dealers[dealership_id] = d
            if s:
                self._services[service_type_id] = s
        return d, s
