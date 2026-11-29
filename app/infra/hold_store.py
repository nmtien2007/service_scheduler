"""Hold store port (HoldStore) and its in-memory adapter (InMemoryHoldStore).

A Redis adapter (Lua script + Sorted Set) would implement the same port."""

import asyncio
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.errors import NoCapacity
from app.timeutil import Clock


@dataclass(slots=True)
class Hold:
    token: str
    client_id: str
    dealership_id: str
    service_type_id: str
    start: datetime
    end: datetime
    bay_type: str
    skill: str
    expires_at: datetime


CapacityFn = Callable[[list[Hold]], Awaitable[bool]]


class HoldStore(ABC):
    """Port for temporary slot holds.

    Contract every adapter must honour:
      * expired holds are never returned (``active``/``get`` treat them as absent);
      * ``create_hold`` is atomic per dealership: the capacity check and the insert cannot
        interleave with another ``create_hold`` for the same dealership;
      * a client has at most one live hold; creating a new one replaces the old one, and
        the old one does not count against the new one's capacity check;
      * ``create_hold`` raises ``NoCapacity`` when ``capacity_fn`` rejects.
    All methods are async because real adapters do network I/O.
    """

    @abstractmethod
    async def active(self, dealership_id: str, exclude_token: str | None = None) -> list[Hold]: ...

    @abstractmethod
    async def get(self, token: str) -> Hold | None: ...

    @abstractmethod
    async def delete(self, token: str) -> None: ...

    @abstractmethod
    async def extend(self, token: str, seconds: int) -> None: ...

    @abstractmethod
    async def create_hold(
        self,
        *,
        client_id: str,
        dealership_id: str,
        service_type_id: str,
        start: datetime,
        end: datetime,
        bay_type: str,
        skill: str,
        ttl_seconds: int,
        capacity_fn: CapacityFn,
    ) -> Hold: ...


class InMemoryHoldStore(HoldStore):
    """Atomicity: one asyncio.Lock per dealership around check-and-insert. Everything else
    is synchronous dict work (atomic on the event loop)."""

    def __init__(self, clock: Clock):
        self._clock = clock
        self._holds: dict[str, Hold] = {}
        self._by_dealer: dict[str, dict[str, Hold]] = {}
        self._by_client: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _remove(self, hold: Hold) -> None:
        self._holds.pop(hold.token, None)
        self._by_dealer.get(hold.dealership_id, {}).pop(hold.token, None)
        if self._by_client.get(hold.client_id) == hold.token:
            del self._by_client[hold.client_id]

    async def active(self, dealership_id: str, exclude_token: str | None = None) -> list[Hold]:
        return self._active(dealership_id, exclude_token)

    def _active(self, dealership_id: str, exclude_token: str | None = None) -> list[Hold]:
        now = self._clock()
        bucket = self._by_dealer.get(dealership_id)
        if not bucket:
            return []
        live = []
        for hold in list(bucket.values()):
            if hold.expires_at <= now:
                self._remove(hold)
            elif hold.token != exclude_token:
                live.append(hold)
        return live

    async def get(self, token: str) -> Hold | None:
        return self._get(token)

    def _get(self, token: str) -> Hold | None:
        hold = self._holds.get(token)
        if hold is not None and hold.expires_at <= self._clock():
            self._remove(hold)
            return None
        return hold

    async def delete(self, token: str) -> None:
        self._delete(token)

    def _delete(self, token: str) -> None:
        hold = self._holds.get(token)
        if hold:
            self._remove(hold)

    async def extend(self, token: str, seconds: int) -> None:
        hold = self._get(token)
        if hold:
            hold.expires_at = max(hold.expires_at, self._clock() + timedelta(seconds=seconds))

    async def create_hold(
        self,
        *,
        client_id: str,
        dealership_id: str,
        service_type_id: str,
        start: datetime,
        end: datetime,
        bay_type: str,
        skill: str,
        ttl_seconds: int,
        capacity_fn: CapacityFn,
    ) -> Hold:
        lock = self._locks.setdefault(dealership_id, asyncio.Lock())
        async with lock:
            old_token = self._by_client.get(client_id)
            # The client's previous hold is replaced, so it must not count against the new one.
            others = self._active(dealership_id, exclude_token=old_token)
            if not await capacity_fn(others):
                raise NoCapacity("no capacity for the requested slot")
            if old_token:
                self._delete(old_token)
            hold = Hold(
                uuid.uuid4().hex,
                client_id,
                dealership_id,
                service_type_id,
                start,
                end,
                bay_type,
                skill,
                self._clock() + timedelta(seconds=ttl_seconds),
            )
            self._holds[hold.token] = hold
            self._by_dealer.setdefault(dealership_id, {})[hold.token] = hold
            self._by_client[client_id] = hold.token
            return hold
