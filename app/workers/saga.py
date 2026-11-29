"""Saga orchestrator. The DB is the source of truth: the hold is never consulted here.

Each dealership has a single consumer (see BookingQueue), and the find-and-confirm runs in
one BEGIN IMMEDIATE transaction using two set-based queries, so there is no N+1 and no
concurrent double assignment."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import exists, func, select, true, update
from sqlalchemy.orm import Session, joinedload

from app.db.models import Appointment, ServiceBay, Technician, TechnicianShift
from app.infra.hold_store import HoldStore
from app.infra.status_store import StatusStore
from app.timeutil import iso, utcnow

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    status: str  # CONFIRMED | FAILED
    reason: str | None = None
    technician_name: str | None = None
    bay_number: str | None = None
    customer_id: str | None = None
    vehicle_id: str | None = None
    start_time: str | None = None


def _free_bay(session: Session, dealership_id: str, bay_type: str, start: str, end: str):
    taken = exists().where(
        Appointment.bay_id == ServiceBay.id,
        Appointment.status == "CONFIRMED",
        Appointment.start_time < end,
        Appointment.end_time > start,
    )
    return session.execute(
        select(ServiceBay.id, ServiceBay.bay_number)
        .where(
            ServiceBay.dealership_id == dealership_id,
            ServiceBay.is_active == true(),
            ServiceBay.bay_type == bay_type,
            ~taken,
        )
        .order_by(ServiceBay.bay_number)
        .limit(1)
    ).first()


def _free_tech(session: Session, dealership_id: str, skill: str, start: str, end: str):
    """Least-loaded free technician that day (one statement; the count is a correlated subquery)."""
    skills = func.json_each(Technician.skills).table_valued("value")
    on_shift = exists().where(
        TechnicianShift.technician_id == Technician.id,
        TechnicianShift.shift_start <= start,
        TechnicianShift.shift_end >= end,
    )
    taken = exists().where(
        Appointment.technician_id == Technician.id,
        Appointment.status == "CONFIRMED",
        Appointment.start_time < end,
        Appointment.end_time > start,
    )
    day = start[:10]
    load = (
        select(func.count())
        .select_from(Appointment)
        .where(
            Appointment.technician_id == Technician.id,
            Appointment.status == "CONFIRMED",
            Appointment.start_time >= day + "T00:00:00Z",
            Appointment.start_time <= day + "T23:59:59Z",
        )
        .scalar_subquery()
    )
    return session.execute(
        select(Technician.id, Technician.name)
        .where(
            Technician.dealership_id == dealership_id,
            Technician.is_active == true(),
            exists().select_from(skills).where(skills.c.value == skill),
            on_shift,
            ~taken,
        )
        .order_by(load, Technician.id)
        .limit(1)
    ).first()


def confirm_tx(session: Session, booking_id: str) -> Outcome | None:
    """Runs in a BEGIN IMMEDIATE transaction (see Container.write): the find-and-confirm is
    atomic, and the session commits when this returns."""
    appt = session.scalar(
        select(Appointment)
        .options(joinedload(Appointment.service_type))
        .where(Appointment.id == booking_id)
    )
    if appt is None or appt.status != "PROCESSING":
        return None  # duplicate / redelivered message: no-op
    svc = appt.service_type
    start, end = appt.start_time, appt.end_time
    bay = _free_bay(session, appt.dealership_id, svc.required_bay_type, start, end)
    tech = _free_tech(session, appt.dealership_id, svc.required_skill, start, end)
    appt.updated_at = iso(utcnow())
    if bay and tech:
        appt.status, appt.bay_id, appt.technician_id = "CONFIRMED", bay.id, tech.id
        return Outcome(
            "CONFIRMED", None, tech.name, bay.bay_number, appt.customer_id, appt.vehicle_id, start
        )
    appt.status, appt.failure_reason = "FAILED", "NO_RESOURCES"
    return Outcome("FAILED", "NO_RESOURCES")


def mark_failed(session: Session, booking_id: str, reason: str) -> Outcome:
    session.execute(
        update(Appointment)
        .where(Appointment.id == booking_id, Appointment.status == "PROCESSING")
        .values(status="FAILED", failure_reason=reason, updated_at=iso(utcnow()))
    )
    return Outcome("FAILED", reason)


class SagaWorker:
    def __init__(
        self,
        write: Callable[..., Awaitable],
        holds: HoldStore,
        status: StatusStore,
        notifier,
        status_ttl: int,
    ):
        self.write, self.holds, self.status, self.notifier = write, holds, status, notifier
        self.status_ttl = status_ttl

    async def handle(self, msg: dict) -> None:
        booking_id = msg["booking_id"]
        try:
            outcome = await self.write(confirm_tx, booking_id)
        except Exception:
            log.exception("saga failed for booking %s", booking_id)
            outcome = await self.write(mark_failed, booking_id, "INTERNAL_ERROR")
        if outcome is None:
            return
        await self.holds.delete(msg["hold_token"])
        payload = {"booking_id": booking_id, "status": outcome.status}
        if outcome.status == "CONFIRMED":
            payload |= {
                "technician_name": outcome.technician_name,
                "bay_number": outcome.bay_number,
            }
        else:
            payload["reason"] = outcome.reason
        self.status.set(booking_id, payload, self.status_ttl)
        if outcome.status == "CONFIRMED":
            try:  # a notification failure must never change booking state
                await self.notifier.notify_confirmed(
                    payload
                    | {
                        "customer_id": outcome.customer_id,
                        "vehicle_id": outcome.vehicle_id,
                        "start_time": outcome.start_time,
                    }
                )
            except Exception:
                log.exception("notification failed for booking %s", booking_id)
