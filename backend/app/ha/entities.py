"""Mapping from Hestia's view of the house to HA entity/service ids.

Defaults match the mock. When the real HA instance is stood up, override any
of these with HESTIA_ENTITY_MAP (a JSON object merged over the defaults).
"""
import json
import os
from dataclasses import dataclass, field


def _default_lights() -> dict[str, str]:
    return {
        "light.living_room": "Living Room",
        "light.kitchen": "Kitchen",
        "light.dining_room": "Dining Room",
        "light.hallway": "Hallway",
        "light.bedroom": "Bedroom",
        "light.office": "Office",
    }


def _default_sleep_sides() -> dict[str, dict[str, str]]:
    return {
        "blake": {"entity": "climate.dock_pro_blake", "label": "Blake"},
        "partner": {"entity": "climate.dock_pro_partner", "label": "Partner"},
    }


def _default_people() -> dict[str, str]:
    return {"person.blake": "Blake", "person.partner": "Partner"}


@dataclass
class EntityMap:
    thermostat: str = "climate.thermostat"
    indoor_temp: str = "sensor.indoor_temperature"
    outdoor_temp: str = "sensor.outdoor_temperature"
    evening_phase: str = "sensor.evening_phase"      # HA-computed circadian state
    evening_mode: str = "input_select.evening_mode"  # normal / late / paused
    lights: dict[str, str] = field(default_factory=_default_lights)
    sleep_sides: dict[str, dict[str, str]] = field(default_factory=_default_sleep_sides)
    people: dict[str, str] = field(default_factory=_default_people)
    # Scripts Hestia triggers; the automation logic behind them lives in HA.
    script_normal_evening: str = "script.hestia_normal_evening"
    script_late_evening: str = "script.hestia_late_evening"
    script_evening_pause: str = "script.hestia_evening_pause"
    script_evening_resume: str = "script.hestia_evening_resume"
    # System screen sensors
    pi_cpu: str = "sensor.system_monitor_processor_use"
    pi_memory: str = "sensor.system_monitor_memory_use_percent"
    pi_temp: str = "sensor.system_monitor_processor_temperature"
    last_backup: str = "sensor.backup_last_successful"
    cloud_link: str = "binary_sensor.cloud_connected"      # Nabu Casa / Alexa bridge
    unifi_presence: str = "binary_sensor.unifi_gateway_online"

    @classmethod
    def load(cls) -> "EntityMap":
        m = cls()
        raw = os.environ.get("HESTIA_ENTITY_MAP", "")
        if raw:
            for key, value in json.loads(raw).items():
                if hasattr(m, key):
                    setattr(m, key, value)
        return m

    def side(self, key: str) -> dict[str, str]:
        return self.sleep_sides[key]
