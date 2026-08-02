"""Mock Home Assistant client.

Replays a realistic, deterministic day of house state — including routine
cloud-integration dropouts — so the full UI is developable and demoable with
no HA instance. Selected with HESTIA_HA_MODE=mock.

Also exposes debug hooks (drive via /api/debug/* in mock mode) to force
subsystem unavailability and to sever/restore the HA link for the
degradation drill.
"""
import asyncio
import contextlib
import math
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .client import ConnectionCallback, EntityState, HAError, StateCallback
from .entities import EntityMap

THERMOSTAT_SCHEDULE = [("06:00", 68.0), ("08:30", 66.0), ("17:00", 69.0), ("22:00", 64.0)]
DOCK_SCHEDULES = {
    "blake": [("22:00", 78.0), ("23:30", 72.0), ("03:00", 68.0), ("05:30", 74.0)],
    "partner": [("22:00", 82.0), ("23:30", 78.0), ("03:00", 74.0), ("05:30", 79.0)],
}
SUNSET = "20:14"
CUTOFF = "21:30"
SLEEP_TARGET = "22:30"


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _scheduled_value(schedule: list[tuple[str, float]], local: datetime) -> float:
    """Value of a daily step schedule at a local time (wraps past midnight)."""
    now_m = local.hour * 60 + local.minute
    current = schedule[-1][1]
    for at, value in schedule:
        if _minutes(at) <= now_m:
            current = value
    return current


class MockHAClient:
    def __init__(self, entity_map: EntityMap, tz: str = "America/New_York",
                 tick_seconds: float = 2.0, apply_delay: float = 1.5,
                 flaky_honeywell: bool = True, auto_flap: bool = True):
        self.map = entity_map
        self.tz = ZoneInfo(tz)
        self.tick_seconds = tick_seconds
        self.apply_delay = apply_delay
        self.flaky_honeywell = flaky_honeywell
        self.auto_flap = auto_flap

        self.connected = False
        self._states: dict[str, EntityState] = {}
        self._state_cbs: list[StateCallback] = []
        self._conn_cbs: list[ConnectionCallback] = []
        self._tick_task: asyncio.Task | None = None
        self._pending: set[asyncio.Task] = set()
        self._honeywell_commands = 0
        self._forced_unavailable: set[str] = set()  # subsystem keys: sleepme/honeywell/caseta/unifi/alexa
        self._severed = False  # degradation drill: HA link cut

    # ---- HAClient protocol ----

    def on_state_changed(self, cb: StateCallback) -> None:
        self._state_cbs.append(cb)

    def on_connection_changed(self, cb: ConnectionCallback) -> None:
        self._conn_cbs.append(cb)

    async def start(self) -> None:
        self._seed()
        self.connected = True
        await self._fire_connection(True)
        self._tick_task = asyncio.create_task(self._tick_loop())

    async def stop(self) -> None:
        for task in [self._tick_task, *self._pending]:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._pending.clear()
        self.connected = False

    async def get_states(self) -> list[EntityState]:
        if self._severed:
            raise HAError("mock: HA link severed")
        return list(self._states.values())

    async def get_states_dict(self) -> dict[str, EntityState]:
        return {s.entity_id: s for s in await self.get_states()}

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None:
        if self._severed:
            raise HAError("mock: HA link severed")
        entity_id = data.get("entity_id", "")
        if domain == "climate" and service == "set_temperature":
            await self._handle_set_temperature(entity_id, float(data["temperature"]))
        elif domain == "climate" and service == "set_preset_mode":
            await self._handle_resume_schedule(entity_id)
        elif domain == "script" and service == "turn_on":
            await self._handle_script(entity_id)
        else:
            raise HAError(f"mock: unsupported service {domain}.{service}")

    # ---- Debug hooks (mock mode only; wired to /api/debug/*) ----

    async def debug_sever(self) -> None:
        """Simulate HA becoming unreachable mid-session."""
        self._severed = True
        self.connected = False
        await self._fire_connection(False)

    async def debug_restore(self) -> None:
        self._severed = False
        self.connected = True
        await self._fire_connection(True)

    async def debug_set_subsystem(self, subsystem: str, available: bool) -> None:
        if available:
            self._forced_unavailable.discard(subsystem)
        else:
            self._forced_unavailable.add(subsystem)
        await self._apply_availability()

    # ---- internals ----

    def _now(self) -> datetime:
        return datetime.now(timezone.utc)

    def _local(self) -> datetime:
        return self._now().astimezone(self.tz)

    def _seed(self) -> None:
        local = self._local()
        for entity_id, name in self.map.lights.items():
            self._set(entity_id, "off", {"friendly_name": name, "brightness": None}, quiet=True)
        self._set(self.map.thermostat, "heat", {
            "friendly_name": "Thermostat",
            "current_temperature": 68.5,
            "temperature": _scheduled_value(THERMOSTAT_SCHEDULE, local),
            "scheduled_temperature": _scheduled_value(THERMOSTAT_SCHEDULE, local),
            "schedule": [{"at": at, "temp": t} for at, t in THERMOSTAT_SCHEDULE],
            "hvac_action": "idle",
            "preset_mode": "none",
            "away": False,
        }, quiet=True)
        self._set(self.map.indoor_temp, "68.5", {"unit_of_measurement": "°F"}, quiet=True)
        self._set(self.map.outdoor_temp, "74.0", {"unit_of_measurement": "°F"}, quiet=True)
        for key, side in self.map.sleep_sides.items():
            sched = DOCK_SCHEDULES.get(key, DOCK_SCHEDULES["blake"])
            self._set(side["entity"], "auto", {
                "friendly_name": f"Dock Pro — {side['label']}",
                "current_temperature": 80.0,
                "temperature": _scheduled_value(sched, local),
                "scheduled_temperature": _scheduled_value(sched, local),
                "schedule": [{"at": at, "temp": t} for at, t in sched],
                "water_level": "low" if key == "partner" else "ok",
            }, quiet=True)
        for entity_id, name in self.map.people.items():
            self._set(entity_id, "home", {"friendly_name": name}, quiet=True)
        self._set(self.map.evening_phase, "day", {
            "sunset": SUNSET, "cutoff": CUTOFF, "sleep_target": SLEEP_TARGET, "progress_pct": 0,
        }, quiet=True)
        self._set(self.map.evening_mode, "normal", {}, quiet=True)
        self._set(self.map.pi_cpu, "9.4", {"unit_of_measurement": "%"}, quiet=True)
        self._set(self.map.pi_memory, "34.1", {"unit_of_measurement": "%"}, quiet=True)
        self._set(self.map.pi_temp, "52.3", {"unit_of_measurement": "°C"}, quiet=True)
        backup = (self._now() - timedelta(hours=9)).isoformat()
        self._set(self.map.last_backup, backup, {}, quiet=True)
        self._set(self.map.cloud_link, "on", {"friendly_name": "Nabu Casa"}, quiet=True)
        self._set(self.map.unifi_presence, "on", {"friendly_name": "UniFi Gateway"}, quiet=True)

    def _set(self, entity_id: str, state: str, attributes: dict | None = None, quiet: bool = False) -> None:
        prev = self._states.get(entity_id)
        attrs = dict(prev.attributes) if prev else {}
        if attributes:
            attrs.update(attributes)
        st = EntityState(entity_id=entity_id, state=state, attributes=attrs, last_updated=self._now())
        changed = prev is None or prev.state != st.state or prev.attributes != st.attributes
        self._states[entity_id] = st
        if changed and not quiet and not self._severed:
            self._schedule(self._fire_state(st))

    def _schedule(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _fire_state(self, st: EntityState) -> None:
        if self._severed:  # a cut HA link delivers nothing, whatever the caller
            return
        for cb in self._state_cbs:
            await cb(st)

    async def _fire_connection(self, up: bool) -> None:
        for cb in self._conn_cbs:
            await cb(up)

    async def _tick_loop(self) -> None:
        while True:
            try:
                self._tick()
            except Exception:  # a bad tick must not kill the mock
                pass
            await asyncio.sleep(self.tick_seconds)

    def _tick(self) -> None:
        local = self._local()
        minute_of_day = local.hour * 60 + local.minute + local.second / 60

        # Outdoor temp: daily sine, peak 16:00
        outdoor = 68 + 10 * math.sin((minute_of_day - 600) / 1440 * 2 * math.pi)
        self._set(self.map.outdoor_temp, f"{outdoor:.1f}")

        # Thermostat drifts toward target; follows schedule unless a hold is active
        th = self._states[self.map.thermostat]
        scheduled = _scheduled_value(THERMOSTAT_SCHEDULE, local)
        target = th.attributes["temperature"]
        if th.attributes.get("preset_mode") == "none":
            target = scheduled
        current = th.attributes["current_temperature"]
        drift = max(-0.2, min(0.2, (target - current) * 0.1))
        current = round(current + drift, 1)
        action = "heating" if target - current > 0.3 else ("cooling" if current - target > 0.3 else "idle")
        self._set(self.map.thermostat, th.state, {
            "current_temperature": current, "temperature": target,
            "scheduled_temperature": scheduled, "hvac_action": action,
        })
        self._set(self.map.indoor_temp, f"{current:.1f}")

        # Dock Pros track their curves
        for key, side in self.map.sleep_sides.items():
            entity = side["entity"]
            st = self._states[entity]
            if not st.available:
                continue
            sched = _scheduled_value(DOCK_SCHEDULES.get(key, DOCK_SCHEDULES["blake"]), local)
            tgt = st.attributes["temperature"] if st.attributes.get("hold") else sched
            cur = st.attributes["current_temperature"]
            cur = round(cur + max(-0.4, min(0.4, (tgt - cur) * 0.15)), 1)
            self._set(entity, st.state, {
                "current_temperature": cur, "temperature": tgt, "scheduled_temperature": sched,
            })

        # Evening phase from wall clock
        mode = self._states[self.map.evening_mode].state
        cutoff_m = _minutes(CUTOFF) + (60 if mode == "late" else 0)
        sunset_m, sleep_m = _minutes(SUNSET), _minutes(SLEEP_TARGET) + (60 if mode == "late" else 0)
        if minute_of_day < sunset_m:
            phase, pct = "day", 0.0
        elif minute_of_day < cutoff_m:
            phase, pct = "dimming", (minute_of_day - sunset_m) / max(1, cutoff_m - sunset_m) * 100
        elif minute_of_day < sleep_m:
            phase, pct = "cutoff", 100.0
        else:
            phase, pct = "sleep", 100.0
        if mode == "paused":
            phase = "paused"
        self._set(self.map.evening_phase, phase, {
            "sunset": SUNSET,
            "cutoff": f"{cutoff_m // 60 % 24:02d}:{cutoff_m % 60:02d}",
            "sleep_target": f"{sleep_m // 60 % 24:02d}:{sleep_m % 60:02d}",
            "progress_pct": round(pct),
        })

        # Lights follow the evening story
        after_sunset = minute_of_day >= sunset_m
        past_cutoff = minute_of_day >= cutoff_m
        for i, (entity_id, _name) in enumerate(self.map.lights.items()):
            if mode == "paused":
                break  # frozen: automation suspended, leave lights as they are
            if not after_sunset:
                on = entity_id == "light.office" and 9 * 60 <= minute_of_day < 17 * 60
                self._set(entity_id, "on" if on else "off", {"brightness": 255 if on else None})
            else:
                on = not past_cutoff or entity_id in ("light.hallway", "light.bedroom")
                dim = int(255 * (1 - (self._states[self.map.evening_phase].attributes["progress_pct"] / 100) * 0.7))
                self._set(entity_id, "on" if on and i < 4 + (0 if past_cutoff else 2) else "off",
                          {"brightness": dim if on else None})

        # Presence: partner arrives home at 17:30, leaves 08:10 on the mock's script
        partner = [e for e, n in self.map.people.items() if "partner" in e]
        if partner:
            home = not (8 * 60 + 10 <= minute_of_day < 17 * 60 + 30)
            self._set(partner[0], "home" if home else "not_home")

        # Pi vitals wander gently
        cpu = 12 + 6 * math.sin(minute_of_day / 7)
        self._set(self.map.pi_cpu, f"{cpu:.1f}")

        # Routine cloud dropouts: Sleepme goes unavailable :40–:43 every hour.
        if self.auto_flap:
            flap = 40 <= local.minute <= 43
            if flap and "sleepme" not in self._forced_unavailable:
                self._forced_unavailable.add("sleepme")
                self._schedule(self._apply_availability())
            elif not flap and "sleepme" in self._forced_unavailable:
                self._forced_unavailable.discard("sleepme")
                self._schedule(self._apply_availability())

    def _subsystem_entities(self, subsystem: str) -> list[str]:
        if subsystem == "sleepme":
            return [s["entity"] for s in self.map.sleep_sides.values()]
        if subsystem == "honeywell":
            return [self.map.thermostat]
        if subsystem == "caseta":
            return list(self.map.lights)
        if subsystem == "unifi":
            return [self.map.unifi_presence]
        if subsystem == "alexa":
            return [self.map.cloud_link]
        return []

    async def _apply_availability(self) -> None:
        for subsystem in ("sleepme", "honeywell", "caseta", "unifi", "alexa"):
            down = subsystem in self._forced_unavailable
            for entity_id in self._subsystem_entities(subsystem):
                st = self._states.get(entity_id)
                if st is None:
                    continue
                if down and st.available:
                    attrs = dict(st.attributes)
                    attrs["_prior_state"] = st.state  # restored verbatim later
                    self._states[entity_id] = EntityState(
                        entity_id, "unavailable", attrs, self._now())
                    await self._fire_state(self._states[entity_id])
                elif not down and not st.available:
                    restored = dict(st.attributes)
                    prior = restored.pop("_prior_state", "auto")
                    self._states[entity_id] = EntityState(entity_id, prior, restored, self._now())
                    await self._fire_state(self._states[entity_id])

    async def _handle_set_temperature(self, entity_id: str, temperature: float) -> None:
        st = self._states.get(entity_id)
        if st is None:
            raise HAError(f"mock: unknown entity {entity_id}")
        if not st.available:
            raise HAError(f"mock: {entity_id} unavailable")
        if entity_id == self.map.thermostat and self.flaky_honeywell:
            self._honeywell_commands += 1
            if self._honeywell_commands % 3 == 1:
                return  # TCC silently swallows the command; commander's confirm step catches this
        self._schedule(self._apply_temperature(entity_id, temperature))

    async def _apply_temperature(self, entity_id: str, temperature: float) -> None:
        await asyncio.sleep(self.apply_delay)
        st = self._states.get(entity_id)
        if st is None or not st.available:
            return
        attrs = {"temperature": temperature, "hold": True}
        if entity_id == self.map.thermostat:
            attrs["preset_mode"] = "temporary_hold"
        self._set(entity_id, st.state, attrs)

    async def _handle_resume_schedule(self, entity_id: str) -> None:
        st = self._states.get(entity_id)
        if st is None:
            raise HAError(f"mock: unknown entity {entity_id}")
        local = self._local()
        if entity_id == self.map.thermostat:
            sched = _scheduled_value(THERMOSTAT_SCHEDULE, local)
            self._set(entity_id, st.state, {"temperature": sched, "preset_mode": "none", "hold": False})
        else:
            for key, side in self.map.sleep_sides.items():
                if side["entity"] == entity_id:
                    sched = _scheduled_value(DOCK_SCHEDULES.get(key, DOCK_SCHEDULES["blake"]), local)
                    self._set(entity_id, st.state, {"temperature": sched, "hold": False})

    async def _handle_script(self, entity_id: str) -> None:
        m = self.map
        modes = {
            m.script_normal_evening: "normal",
            m.script_late_evening: "late",
            m.script_evening_pause: "paused",
            m.script_evening_resume: "normal",
        }
        if entity_id not in modes:
            raise HAError(f"mock: unknown script {entity_id}")
        self._set(m.evening_mode, modes[entity_id])
