"""Deterministic mock data. Idempotent: fixed ids + ON CONFLICT DO NOTHING; bulk executemany."""

import argparse
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.db.migrate import migrate
from app.db.models import (
    Appointment,
    Dealership,
    ServiceBay,
    ServiceType,
    Technician,
    TechnicianShift,
)
from app.db.session import close_all, session_scope
from app.timeutil import WEEKDAYS, iso, local_to_utc, utcnow

D1_HOURS = {
    "mon": ["08:00", "17:00"],
    "tue": ["08:00", "17:00"],
    "wed": ["08:00", "17:00"],
    "thu": ["08:00", "17:00"],
    "fri": ["08:00", "17:00"],
    "sat": ["09:00", "13:00"],
    "sun": None,
}
D2_HOURS = {d: ["07:00", "18:00"] for d in WEEKDAYS[:6]} | {"sun": None}

DEALERSHIPS = [
    ("d1", "Downtown Motors", "America/Chicago", D1_HOURS),
    ("d2", "Harbor Auto", "America/New_York", D2_HOURS),
]
SERVICE_TYPES = [
    ("st-oil", "Oil Change", 30, "lift", "oil_change"),
    ("st-tire", "Tire Rotation", 30, "lift", "tires"),
    ("st-brake", "Brake Service", 90, "lift", "brakes"),
    ("st-diag", "Diagnostics", 60, "diagnostic", "diagnostics"),
]
BAYS = [
    ("d1-b1", "d1", "B1", "lift", 1),
    ("d1-b2", "d1", "B2", "lift", 1),
    ("d1-b3", "d1", "B3", "diagnostic", 1),
    ("d2-b1", "d2", "B1", "lift", 1),
    ("d2-b2", "d2", "B2", "lift", 1),
    ("d2-b3", "d2", "B3", "diagnostic", 1),
    ("d2-b4", "d2", "B4", "lift", 0),
]
# id, dealership, name, skills, active, shift windows (local), weekdays count (5 = Mon-Fri)
TECHS = [
    ("d1-ana", "d1", "Ana", ["oil_change", "tires", "brakes"], 1, [("08:00", "17:00")], 5),
    (
        "d1-binh",
        "d1",
        "Binh",
        ["oil_change", "brakes"],
        1,
        [("08:00", "12:00"), ("13:00", "17:00")],
        5,
    ),
    ("d1-carlos", "d1", "Carlos", ["diagnostics", "oil_change"], 1, [("08:00", "17:00")], 5),
    ("d1-dana", "d1", "Dana", ["oil_change", "brakes"], 0, [("08:00", "17:00")], 5),
    ("d2-evan", "d2", "Evan", ["oil_change", "tires"], 1, [("07:00", "18:00")], 6),
    ("d2-fiona", "d2", "Fiona", ["brakes", "diagnostics"], 1, [("07:00", "18:00")], 6),
    ("d2-gus", "d2", "Gus", ["oil_change"], 1, [("07:00", "12:00")], 6),
]


def is_empty(session: Session) -> bool:
    return session.scalar(select(Dealership.id).limit(1)) is None


def _rows(columns: tuple[str, ...], tuples) -> list[dict]:
    return [dict(zip(columns, t, strict=True)) for t in tuples]


def _insert_ignore(session: Session, model, columns: tuple[str, ...], tuples) -> None:
    """Idempotent bulk insert (one executemany): existing primary keys are left untouched."""
    session.execute(insert(model).on_conflict_do_nothing(), _rows(columns, tuples))


def seed(session: Session, base_date: date | None = None, reset: bool = False) -> None:
    """Idempotent mock data. Does not commit: the caller owns the transaction."""
    base_date = base_date or utcnow().date()
    # "Day X" (pre-existing appointments) = first Tuesday on or after base_date.
    day_x = base_date + timedelta(days=(1 - base_date.weekday()) % 7)
    tz = {d[0]: ZoneInfo(d[2]) for d in DEALERSHIPS}
    now = iso(utcnow())

    shifts = []
    for tid, dealer, _n, _s, _a, windows, ndays in TECHS:
        for offset in range(14):
            day = base_date + timedelta(days=offset)
            if day.weekday() >= ndays:
                continue
            for i, (a, b) in enumerate(windows):
                shifts.append(
                    (
                        f"{tid}-{day.isoformat()}-{i}",
                        tid,
                        iso(local_to_utc(day, a, tz[dealer])),
                        iso(local_to_utc(day, b, tz[dealer])),
                    )
                )

    def appt(n, svc, a, b, bay, tech, status):
        return (
            f"appt-{n}",
            f"seed-appt-{n}",
            f"cust-{n}",
            f"veh-{n}",
            "d1",
            svc,
            bay,
            tech,
            iso(local_to_utc(day_x, a, tz["d1"])),
            iso(local_to_utc(day_x, b, tz["d1"])),
            status,
            None,
            now,
            now,
        )

    appointments = [
        appt(1, "st-oil", "09:00", "09:30", "d1-b1", "d1-ana", "CONFIRMED"),
        appt(2, "st-brake", "10:00", "11:30", "d1-b2", "d1-binh", "CONFIRMED"),
        appt(3, "st-diag", "13:00", "14:00", "d1-b3", "d1-carlos", "CONFIRMED"),
        appt(4, "st-diag", "09:00", "10:00", None, None, "CANCELLED"),
        appt(5, "st-oil", "15:00", "15:30", None, None, "FAILED"),
        appt(6, "st-tire", "16:00", "16:30", None, None, "PROCESSING"),
    ]

    if reset:
        for model in (
            Appointment,
            TechnicianShift,
            Technician,
            ServiceBay,
            ServiceType,
            Dealership,
        ):
            session.execute(delete(model))
    _insert_ignore(session, Dealership, ("id", "name", "timezone", "working_hours"), DEALERSHIPS)
    _insert_ignore(
        session,
        ServiceType,
        ("id", "name", "duration_mins", "required_bay_type", "required_skill"),
        SERVICE_TYPES,
    )
    _insert_ignore(
        session, ServiceBay, ("id", "dealership_id", "bay_number", "bay_type", "is_active"), BAYS
    )
    _insert_ignore(
        session,
        Technician,
        ("id", "dealership_id", "name", "skills", "is_active"),
        [(t[0], t[1], t[2], t[3], bool(t[4])) for t in TECHS],
    )
    _insert_ignore(
        session,
        TechnicianShift,
        ("id", "technician_id", "shift_start", "shift_end"),
        shifts,
    )
    _insert_ignore(
        session,
        Appointment,
        (
            "id",
            "idempotency_key",
            "customer_id",
            "vehicle_id",
            "dealership_id",
            "service_type_id",
            "bay_id",
            "technician_id",
            "start_time",
            "end_time",
            "status",
            "failure_reason",
            "created_at",
            "updated_at",
        ),
        appointments,
    )


def main() -> None:
    from app.config import Settings

    p = argparse.ArgumentParser()
    p.add_argument("--db", default=Settings().database_path)
    p.add_argument("--base-date", type=date.fromisoformat, default=None)
    p.add_argument("--reset", action="store_true")
    args = p.parse_args()
    migrate(args.db)
    try:
        with session_scope(args.db, write=True) as session:
            seed(session, args.base_date, args.reset)
    finally:
        close_all(args.db)
    print(f"seeded {args.db}")


if __name__ == "__main__":
    main()
