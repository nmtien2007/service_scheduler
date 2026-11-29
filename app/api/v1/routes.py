from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.deps import C, ClientId
from app.errors import NotFound
from app.models.schemas import (
    AppointmentAccepted,
    AppointmentRequest,
    AvailabilityResponse,
    HoldRequest,
    HoldResponse,
    StatusResponse,
)

router = APIRouter(prefix="/api/v1")


@router.get("/availability", response_model=AvailabilityResponse)
async def availability(
    c: C,
    dealership_id: Annotated[str, Query(alias="dealershipId")],
    service_type_id: Annotated[str, Query(alias="serviceTypeId")],
    day: Annotated[date, Query(alias="date")],
    vehicle_id: Annotated[str | None, Query(alias="vehicleId")] = None,
):
    slots = await c.availability.slots(dealership_id, service_type_id, day)
    dealer, _ = await c.refs.get(dealership_id, service_type_id)
    if dealer is None:
        raise NotFound("dealership not found")
    return AvailabilityResponse(date=day.isoformat(), timezone=str(dealer.tz), slots=slots)


@router.post("/holds", status_code=201, response_model=HoldResponse)
async def create_hold(body: HoldRequest, c: C, client_id: ClientId):
    hold = await c.holds.create(
        client_id, body.dealership_id, body.service_type_id, body.start_time
    )
    return HoldResponse(hold_token=hold.token, expires_in=c.settings.hold_ttl_seconds)


@router.post("/appointments", status_code=202, response_model=AppointmentAccepted)
async def create_appointment(body: AppointmentRequest, c: C, client_id: ClientId):
    booking_id = await c.booking.submit(
        client_id,
        body.hold_token,
        body.customer_id,
        body.vehicle_id,
        body.dealership_id,
        body.service_type_id,
        body.start_time,
    )
    return AppointmentAccepted(booking_id=booking_id)


@router.get(
    "/appointments/{booking_id}/status",
    response_model=StatusResponse,
    response_model_exclude_none=True,
)
async def appointment_status(booking_id: str, c: C):
    return await c.booking.get_status(booking_id)
