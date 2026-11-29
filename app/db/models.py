"""ORM models. They map onto the schema owned by the SQL migrations (app/db/migrations);
the migrations remain the source of truth for DDL, constraints and partial indexes.

Timestamps are stored as ISO-8601 UTC strings ("2026-12-01T14:00:00Z"), which sort and
compare lexicographically, so they are mapped as plain strings on purpose."""

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Dealership(Base):
    __tablename__ = "dealerships"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    timezone: Mapped[str]
    working_hours: Mapped[dict] = mapped_column(JSON)


class ServiceType(Base):
    __tablename__ = "service_types"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    duration_mins: Mapped[int]
    required_bay_type: Mapped[str]
    required_skill: Mapped[str]


class ServiceBay(Base):
    __tablename__ = "service_bays"

    id: Mapped[str] = mapped_column(primary_key=True)
    dealership_id: Mapped[str] = mapped_column(ForeignKey("dealerships.id"))
    bay_number: Mapped[str]
    bay_type: Mapped[str]
    is_active: Mapped[bool] = mapped_column(default=True)


class Technician(Base):
    __tablename__ = "technicians"

    id: Mapped[str] = mapped_column(primary_key=True)
    dealership_id: Mapped[str] = mapped_column(ForeignKey("dealerships.id"))
    name: Mapped[str]
    skills: Mapped[list[str]] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(default=True)


class TechnicianShift(Base):
    __tablename__ = "technician_shifts"

    id: Mapped[str] = mapped_column(primary_key=True)
    technician_id: Mapped[str] = mapped_column(ForeignKey("technicians.id"))
    shift_start: Mapped[str]
    shift_end: Mapped[str]


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[str] = mapped_column(primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    customer_id: Mapped[str]
    vehicle_id: Mapped[str]
    dealership_id: Mapped[str] = mapped_column(ForeignKey("dealerships.id"))
    service_type_id: Mapped[str] = mapped_column(ForeignKey("service_types.id"))
    bay_id: Mapped[str | None] = mapped_column(ForeignKey("service_bays.id"))
    technician_id: Mapped[str | None] = mapped_column(ForeignKey("technicians.id"))
    start_time: Mapped[str] = mapped_column(String)
    end_time: Mapped[str] = mapped_column(String)
    status: Mapped[str]  # PROCESSING | CONFIRMED | FAILED | CANCELLED (CHECK in the DB)
    failure_reason: Mapped[str | None]
    created_at: Mapped[str]
    updated_at: Mapped[str]

    service_type: Mapped[ServiceType] = relationship()
    bay: Mapped[ServiceBay | None] = relationship()
    technician: Mapped[Technician | None] = relationship()
