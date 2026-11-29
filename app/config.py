from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_path: str = "scheduler.db"
    hold_ttl_seconds: int = Field(600, ge=300, le=600)
    hold_extend_on_booking_seconds: int = 300
    booking_status_ttl_seconds: int = 60
    slot_granularity_min: int = Field(30, gt=0)
    max_availability_days_ahead: int = 60
    seed_on_startup: bool = True
