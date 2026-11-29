from datetime import datetime, timedelta

from app.timeutil import Clock


class StatusStore:
    """Stand-in for Redis `booking_status:{id}` keys with TTL."""

    def __init__(self, clock: Clock):
        self._clock = clock
        self._data: dict[str, tuple[dict, datetime]] = {}

    def set(self, booking_id: str, payload: dict, ttl_seconds: int) -> None:
        self._data[booking_id] = (payload, self._clock() + timedelta(seconds=ttl_seconds))

    def get(self, booking_id: str) -> dict | None:
        item = self._data.get(booking_id)
        if item is None:
            return None
        if item[1] <= self._clock():
            del self._data[booking_id]
            return None
        return item[0]
