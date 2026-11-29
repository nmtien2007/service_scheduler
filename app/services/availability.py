from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta

from app.config import Settings
from app.errors import NotFound, ValidationFailed
from app.infra.hold_store import HoldStore
from app.services.capacity import free_counts, slot_is_free
from app.services.reference import DealerRef, RefCache, ServiceRef
from app.timeutil import WEEKDAYS, Clock, local_to_utc


def working_window(dealer: DealerRef, day: date) -> tuple[datetime, datetime] | None:
    hours = dealer.hours.get(WEEKDAYS[day.weekday()])
    if not hours:
        return None
    return local_to_utc(day, hours[0], dealer.tz), local_to_utc(day, hours[1], dealer.tz)


def check_day_in_range(dealer: DealerRef, day: date, now: datetime, max_days: int) -> None:
    today = now.astimezone(dealer.tz).date()
    if day < today or day > today + timedelta(days=max_days):
        raise ValidationFailed("date is in the past or too far ahead")


async def resolve(refs: RefCache, dealership_id: str, service_type_id: str):
    dealer, svc = await refs.get(dealership_id, service_type_id)
    if dealer is None:
        raise NotFound("dealership not found")
    if svc is None:
        raise NotFound("service type not found")
    return dealer, svc


class AvailabilityService:
    def __init__(
        self,
        run: Callable[..., Awaitable],
        refs: RefCache,
        holds: HoldStore,
        clock: Clock,
        settings: Settings,
    ):
        self.run, self.refs, self.holds, self.clock, self.s = run, refs, holds, clock, settings

    async def slots(self, dealership_id: str, service_type_id: str, day: date) -> list[str]:
        dealer, svc = await resolve(self.refs, dealership_id, service_type_id)
        now = self.clock()
        check_day_in_range(dealer, day, now, self.s.max_availability_days_ahead)
        window = working_window(dealer, day)
        if window is None:
            return []
        g = self.s.slot_granularity_min
        starts = candidate_starts(svc, window, g, now)
        if not starts:
            return []
        win_start = local_to_utc(day, "00:00", dealer.tz)
        win_end = local_to_utc(day + timedelta(days=1), "00:00", dealer.tz)
        holds = await self.holds.active(dealership_id)  # snapshot, no lock needed

        def work(session):
            bays, techs = free_counts(session, dealership_id, svc, win_start, win_end, g, holds)
            dur = timedelta(minutes=svc.duration_mins)
            return [t for t in starts if slot_is_free(bays, techs, win_start, g, t, t + dur)]

        free = await self.run(work)
        return [t.astimezone(dealer.tz).strftime("%H:%M") for t in free]


def candidate_starts(
    svc: ServiceRef, window: tuple[datetime, datetime], g: int, now: datetime
) -> list[datetime]:
    open_, close = window
    dur, step = timedelta(minutes=svc.duration_mins), timedelta(minutes=g)
    out, t = [], open_.astimezone(UTC)
    while t + dur <= close:
        if t > now:
            out.append(t)
        t += step
    return out
