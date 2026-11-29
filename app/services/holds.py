from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.errors import ValidationFailed
from app.infra.hold_store import Hold, HoldStore
from app.services.availability import check_day_in_range, resolve, working_window
from app.services.capacity import free_counts, slot_is_free
from app.services.reference import RefCache
from app.timeutil import Clock


class HoldService:
    def __init__(
        self,
        run: Callable[..., Awaitable],
        refs: RefCache,
        store: HoldStore,
        clock: Clock,
        settings: Settings,
    ):
        self.run, self.refs, self.store, self.clock, self.s = run, refs, store, clock, settings

    async def create(
        self, client_id: str, dealership_id: str, service_type_id: str, start_time: datetime
    ) -> Hold:
        dealer, svc = await resolve(self.refs, dealership_id, service_type_id)
        g = self.s.slot_granularity_min
        start = start_time.astimezone(UTC)
        end = start + timedelta(minutes=svc.duration_mins)
        local = start.astimezone(dealer.tz)
        if local.second or local.microsecond or (local.hour * 60 + local.minute) % g:
            raise ValidationFailed(f"start_time must be aligned to {g}-minute slots")
        now = self.clock()
        if start <= now:
            raise ValidationFailed("start_time is in the past")
        check_day_in_range(dealer, local.date(), now, self.s.max_availability_days_ahead)
        window = working_window(dealer, local.date())
        if window is None or start < window[0] or end > window[1]:
            raise ValidationFailed("slot is outside working hours")

        async def capacity_fn(others: list[Hold]) -> bool:
            def work(session):
                bays, techs = free_counts(session, dealership_id, svc, start, end, g, others)
                return slot_is_free(bays, techs, start, g, start, end)

            return await self.run(work)

        return await self.store.create_hold(
            client_id=client_id,
            dealership_id=dealership_id,
            service_type_id=service_type_id,
            start=start,
            end=end,
            bay_type=svc.bay_type,
            skill=svc.skill,
            ttl_seconds=self.s.hold_ttl_seconds,
            capacity_fn=capacity_fn,
        )
