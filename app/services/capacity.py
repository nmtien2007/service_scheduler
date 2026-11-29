"""Bucketed capacity maths. Three set-based queries for any window, then pure Python.
Never queries per slot, per bay or per technician (no N+1)."""

import math
from datetime import datetime, timedelta

from sqlalchemy import exists, func, select, true
from sqlalchemy.orm import Session

from app.db.models import Appointment, ServiceBay, Technician, TechnicianShift
from app.infra.hold_store import Hold
from app.services.reference import ServiceRef
from app.timeutil import iso, parse


def bucket_count(win_start: datetime, win_end: datetime, g: int) -> int:
    return math.ceil((win_end - win_start) / timedelta(minutes=g))


def _span(win_start: datetime, g: int, nb: int, s: datetime, e: datetime) -> tuple[int, int]:
    """Bucket index range overlapped by [s, e)."""
    gs = g * 60
    lo = max(0, int((s - win_start).total_seconds() // gs))
    hi = min(nb, math.ceil((e - win_start).total_seconds() / gs))
    return lo, max(lo, hi)


def free_counts(
    session: Session,
    dealership_id: str,
    svc: ServiceRef,
    win_start: datetime,
    win_end: datetime,
    g: int,
    holds: list[Hold],
) -> tuple[list[int], list[int]]:
    """Free (bays, technicians) per bucket of [win_start, win_end), net of confirmed
    appointments and active holds."""
    nb = bucket_count(win_start, win_end, g)
    ws, we = iso(win_start), iso(win_end)
    bay_ids = set(
        session.scalars(
            select(ServiceBay.id).where(
                ServiceBay.dealership_id == dealership_id,
                ServiceBay.is_active == true(),
                ServiceBay.bay_type == svc.bay_type,
            )
        )
    )
    skills = func.json_each(Technician.skills).table_valued("value")
    shifts = session.execute(
        select(
            TechnicianShift.technician_id, TechnicianShift.shift_start, TechnicianShift.shift_end
        )
        .join(Technician, Technician.id == TechnicianShift.technician_id)
        .where(
            Technician.dealership_id == dealership_id,
            Technician.is_active == true(),
            exists().select_from(skills).where(skills.c.value == svc.skill),
            TechnicianShift.shift_end > ws,
            TechnicianShift.shift_start < we,
        )
    ).all()
    busy = session.execute(
        select(
            Appointment.bay_id,
            Appointment.technician_id,
            Appointment.start_time,
            Appointment.end_time,
        ).where(
            Appointment.dealership_id == dealership_id,
            Appointment.status == "CONFIRMED",
            Appointment.end_time > ws,
            Appointment.start_time < we,
        )
    ).all()

    bay_busy = {b: bytearray(nb) for b in bay_ids}
    tech_ok: dict[str, bytearray] = {}
    gs = g * 60
    for r in shifts:  # a bucket is usable only if a single shift covers it entirely
        s, e = parse(r.shift_start), parse(r.shift_end)
        lo = max(0, math.ceil((s - win_start).total_seconds() / gs))
        hi = min(nb, int((e - win_start).total_seconds() // gs))
        if hi > lo:
            tech_ok.setdefault(r.technician_id, bytearray(nb))[lo:hi] = b"\x01" * (hi - lo)

    for r in busy:
        lo, hi = _span(win_start, g, nb, parse(r.start_time), parse(r.end_time))
        if r.bay_id in bay_busy:
            bay_busy[r.bay_id][lo:hi] = b"\x01" * (hi - lo)
        if r.technician_id in tech_ok:
            tech_ok[r.technician_id][lo:hi] = b"\x00" * (hi - lo)

    bays_free = [len(bay_ids)] * nb
    for arr in bay_busy.values():
        for i, v in enumerate(arr):
            bays_free[i] -= v
    techs_free = [0] * nb
    for arr in tech_ok.values():
        for i, v in enumerate(arr):
            techs_free[i] += v

    for h in holds:  # a hold consumes capacity of its own resource class
        lo, hi = _span(win_start, g, nb, h.start, h.end)
        for i in range(lo, hi):
            if h.bay_type == svc.bay_type:
                bays_free[i] -= 1
            if h.skill == svc.skill:
                techs_free[i] -= 1
    return bays_free, techs_free


def slot_is_free(
    bays: list[int], techs: list[int], win_start: datetime, g: int, start: datetime, end: datetime
) -> bool:
    lo, hi = _span(win_start, g, len(bays), start, end)
    return hi > lo and all(bays[i] >= 1 and techs[i] >= 1 for i in range(lo, hi))
