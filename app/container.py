import asyncio

from app.config import Settings
from app.db.session import session_scope
from app.infra.hold_store import HoldStore, InMemoryHoldStore
from app.infra.notifier import LoggingNotifier
from app.infra.queue import BookingQueue, InMemoryBookingQueue
from app.infra.status_store import StatusStore
from app.services.availability import AvailabilityService
from app.services.booking import BookingService
from app.services.holds import HoldService
from app.services.reference import RefCache
from app.timeutil import Clock, utcnow
from app.workers.saga import SagaWorker


class Container:
    """Wires services together. Swap the infra adapters here to move to Redis/RabbitMQ."""

    def __init__(self, settings: Settings, clock: Clock = utcnow, notifier=None):
        self.settings, self.clock = settings, clock
        self.db_path = settings.database_path
        self.refs = RefCache(self.run)
        # Swap for e.g. RedisHoldStore(redis, clock) (Lua script + Sorted Set).
        self.hold_store: HoldStore = InMemoryHoldStore(clock)
        self.status_store = StatusStore(clock)
        self.notifier = notifier or LoggingNotifier()
        self.saga = SagaWorker(
            self.write,
            self.hold_store,
            self.status_store,
            self.notifier,
            settings.booking_status_ttl_seconds,
        )
        # Swap this one line for e.g. RabbitMQBookingQueue(url, self.saga.handle).
        self.queue: BookingQueue = InMemoryBookingQueue(self.saga.handle)
        self.availability = AvailabilityService(
            self.run, self.refs, self.hold_store, clock, settings
        )
        self.holds = HoldService(self.run, self.refs, self.hold_store, clock, settings)
        self.booking = BookingService(
            self.run,
            self.write,
            self.refs,
            self.hold_store,
            self.status_store,
            self.queue,
            clock,
            settings,
        )

    def _call(self, fn, args, write: bool):
        with session_scope(self.db_path, write=write) as session:
            return fn(session, *args)

    async def run(self, fn, *args):
        """Run fn(session, *args) on a worker thread in a read-only unit of work."""
        return await asyncio.to_thread(self._call, fn, args, False)

    async def write(self, fn, *args):
        """Like run, but in a BEGIN IMMEDIATE transaction that commits when fn returns."""
        return await asyncio.to_thread(self._call, fn, args, True)
