import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.db.models import Appointment
from app.errors import HoldExpired, HoldMismatch, NotFound
from app.infra.hold_store import HoldStore
from app.infra.queue import BookingQueue
from app.infra.status_store import StatusStore
from app.services.availability import resolve
from app.services.reference import RefCache
from app.timeutil import Clock, iso


def _id_by_key(session: Session, key: str) -> str | None:
    return session.scalar(select(Appointment.id).where(Appointment.idempotency_key == key))


def _insert(session: Session, values: dict) -> tuple[str, bool]:
    """Single statement insert-or-ignore, so a double click never raises and never duplicates."""
    stmt = (
        insert(Appointment)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[Appointment.idempotency_key])
    )
    if session.execute(stmt).rowcount == 1:
        return values["id"], True
    return _id_by_key(session, values["idempotency_key"]), False


def _status(session: Session, booking_id: str) -> Appointment | None:
    return session.scalar(
        select(Appointment)
        .options(joinedload(Appointment.technician), joinedload(Appointment.bay))
        .where(Appointment.id == booking_id)
    )


def _processing(session: Session) -> list:
    return session.execute(
        select(Appointment.id, Appointment.idempotency_key, Appointment.dealership_id)
        .where(Appointment.status == "PROCESSING")
        .order_by(Appointment.created_at, Appointment.id)
    ).all()


class BookingService:
    def __init__(
        self,
        run: Callable[..., Awaitable],
        write: Callable[..., Awaitable],
        refs: RefCache,
        holds: HoldStore,
        status: StatusStore,
        queue: BookingQueue,
        clock: Clock,
        settings: Settings,
    ):
        self.run, self.write = run, write
        self.refs, self.holds, self.status = refs, holds, status
        self.queue, self.clock, self.s = queue, clock, settings

    async def submit(
        self,
        client_id: str,
        hold_token: str,
        customer_id: str,
        vehicle_id: str,
        dealership_id: str,
        service_type_id: str,
        start_time: datetime,
    ) -> str:
        _, svc = await resolve(self.refs, dealership_id, service_type_id)
        hold = await self.holds.get(hold_token)
        if hold is None:
            # Possibly a repeat submit after the Saga already consumed the hold.
            existing = await self.run(_id_by_key, hold_token)
            if existing:
                return existing
            raise HoldExpired("hold token is missing or expired")
        start = start_time.astimezone(UTC)
        if (hold.client_id, hold.dealership_id, hold.service_type_id, hold.start) != (
            client_id,
            dealership_id,
            service_type_id,
            start,
        ):
            raise HoldMismatch("hold does not match the booking request")

        await self.holds.extend(hold_token, self.s.hold_extend_on_booking_seconds)
        now = iso(self.clock())
        end = start + timedelta(minutes=svc.duration_mins)
        values = {
            "id": str(uuid.uuid4()),
            "idempotency_key": hold_token,
            "customer_id": customer_id,
            "vehicle_id": vehicle_id,
            "dealership_id": dealership_id,
            "service_type_id": service_type_id,
            "start_time": iso(start),
            "end_time": iso(end),
            "status": "PROCESSING",
            "created_at": now,
            "updated_at": now,
        }
        booking_id, created = await self.write(_insert, values)
        if created:
            self.status.set(
                booking_id,
                {"booking_id": booking_id, "status": "PROCESSING"},
                self.s.booking_status_ttl_seconds,
            )
            self.queue.publish(
                dealership_id,
                {
                    "booking_id": booking_id,
                    "hold_token": hold_token,
                    "dealership_id": dealership_id,
                },
            )
        return booking_id

    async def get_status(self, booking_id: str) -> dict:
        cached = self.status.get(booking_id)  # hot path: no DB
        if cached is not None:
            return cached
        appt = await self.run(_status, booking_id)
        if appt is None:
            raise NotFound("booking not found")
        out = {"booking_id": booking_id, "status": appt.status}
        if appt.status == "CONFIRMED":
            out |= {"technician_name": appt.technician.name, "bay_number": appt.bay.bay_number}
        elif appt.status == "FAILED":
            out["reason"] = appt.failure_reason
        return out

    async def recover(self) -> int:
        """Re-publish PROCESSING bookings left over from a crash or restart."""
        rows = await self.run(_processing)
        for r in rows:
            self.queue.publish(
                r.dealership_id,
                {
                    "booking_id": r.id,
                    "hold_token": r.idempotency_key,
                    "dealership_id": r.dealership_id,
                },
            )
        return len(rows)
