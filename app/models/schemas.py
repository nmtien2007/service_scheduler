from pydantic import AwareDatetime, BaseModel


class HoldRequest(BaseModel):
    dealership_id: str
    service_type_id: str
    start_time: AwareDatetime


class HoldResponse(BaseModel):
    hold_token: str
    expires_in: int


class AppointmentRequest(BaseModel):
    hold_token: str
    customer_id: str
    vehicle_id: str
    dealership_id: str
    service_type_id: str
    start_time: AwareDatetime


class AppointmentAccepted(BaseModel):
    booking_id: str


class AvailabilityResponse(BaseModel):
    date: str
    timezone: str
    slots: list[str]


class StatusResponse(BaseModel):
    booking_id: str
    status: str
    technician_name: str | None = None
    bay_number: str | None = None
    reason: str | None = None
