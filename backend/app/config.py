from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration. Every value can be set via HESTIA_* env vars."""

    model_config = SettingsConfigDict(env_prefix="HESTIA_", env_file=".env", extra="ignore")

    # --- Home Assistant connection ---
    ha_mode: Literal["mock", "real"] = "mock"
    ha_url: str = "http://homeassistant.local:8123"
    ha_token: str = ""

    # --- Persistence ---
    database_url: str = "sqlite+aiosqlite:///./hestia.db"

    # --- Household time rules ---
    timezone: str = "America/New_York"
    wake_time: str = "06:30"            # sleep overrides expire here
    evening_resume_time: str = "06:30"  # "Pause Until Tomorrow" auto-resumes here

    # --- Auth (Tailscale is the perimeter; this only supplies "who" for the audit log) ---
    auth_mode: Literal["none", "pin"] = "none"
    family_members: str = "Blake,Partner"
    family_pin: str = ""
    session_secret: str = "dev-secret-change-me"

    # --- Override engine ---
    expiry_sweep_seconds: float = 5.0
    revert_backoff_base_seconds: float = 5.0
    revert_backoff_max_seconds: float = 300.0
    climate_hold_min_hours: float = 1.0
    climate_hold_max_hours: float = 4.0
    sleep_delta_max_f: float = 10.0
    sleep_target_min_f: float = 55.0
    sleep_target_max_f: float = 110.0

    # --- Honeywell confirm-and-retry ---
    honeywell_confirm_delay_seconds: float = 8.0
    honeywell_max_attempts: int = 3

    # --- Real HA client ---
    ha_reconnect_min_seconds: float = 1.0
    ha_reconnect_max_seconds: float = 60.0

    # --- Snapshots ---
    snapshot_local_time: str = "23:55"

    @property
    def family(self) -> list[str]:
        return [m.strip() for m in self.family_members.split(",") if m.strip()]
