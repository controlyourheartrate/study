from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from .models import CommandStatus, OverrideKind, OverrideStatus


class OverrideInfo(BaseModel):
    id: int
    kind: OverrideKind
    target: str
    label: str
    payload: dict = Field(default_factory=dict)
    issued_by: str
    issued_at: datetime
    expires_at: datetime
    status: OverrideStatus
    command_status: CommandStatus | None = None
    command_attempts: int = 0


class OverrideEventOut(BaseModel):
    at: datetime
    event: str
    detail: dict = Field(default_factory=dict)


class OverrideRecord(OverrideInfo):
    completed_at: datetime | None = None
    last_error: str | None = None
    events: list[OverrideEventOut] = Field(default_factory=list)


class LightView(BaseModel):
    entity_id: str
    name: str
    on: bool
    brightness_pct: int | None = None


class SchedulePoint(BaseModel):
    at: str
    temp: float


class ClimateView(BaseModel):
    available: bool
    mode: str | None = None
    hvac_action: str | None = None
    current_f: float | None = None
    target_f: float | None = None
    scheduled_f: float | None = None
    schedule: list[SchedulePoint] = Field(default_factory=list)
    away: bool = False
    hold: OverrideInfo | None = None


class SleepSideView(BaseModel):
    key: str
    label: str
    available: bool
    current_f: float | None = None
    target_f: float | None = None
    scheduled_f: float | None = None
    water_low: bool = False
    schedule: list[SchedulePoint] = Field(default_factory=list)
    override: OverrideInfo | None = None


class PersonView(BaseModel):
    name: str
    home: bool


class EveningView(BaseModel):
    phase: str          # day | dimming | cutoff | sleep | paused | unknown
    mode: str           # normal | late | paused
    sunset: str | None = None
    cutoff: str | None = None
    sleep_target: str | None = None
    progress_pct: int = 0
    override: OverrideInfo | None = None


class SubsystemView(BaseModel):
    key: str
    label: str
    status: Literal["ok", "unavailable", "unknown"]
    detail: str


class SystemView(BaseModel):
    ha_connected: bool
    subsystems: list[SubsystemView] = Field(default_factory=list)
    pi_cpu_pct: float | None = None
    pi_mem_pct: float | None = None
    pi_temp_c: float | None = None
    last_backup: str | None = None
    revert_alerts: int = 0  # overrides past expiry whose revert hasn't landed yet


class HouseState(BaseModel):
    as_of: datetime                 # when this state was last fed by HA
    ha_connected: bool
    lights_on: int = 0
    lights_total: int = 0
    lights: list[LightView] = Field(default_factory=list)
    indoor_f: float | None = None
    outdoor_f: float | None = None
    climate: ClimateView
    sleep: list[SleepSideView] = Field(default_factory=list)
    people: list[PersonView] = Field(default_factory=list)
    evening: EveningView
    system: SystemView
    active_overrides: list[OverrideInfo] = Field(default_factory=list)


# ---- request bodies ----

class ClimateHoldRequest(BaseModel):
    target_f: float = Field(ge=60, le=85)
    hours: float = Field(description="Hold duration; validated against configured 1–4h bounds")


class SleepTargetRequest(BaseModel):
    side: str
    delta_f: float = Field(description="Adjustment vs tonight's scheduled target")


class EveningRequest(BaseModel):
    mode: Literal["normal", "late", "pause"]


class LoginRequest(BaseModel):
    name: str
    pin: str
