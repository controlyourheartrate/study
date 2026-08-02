import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.ha.client import EntityState, HAError
from app.main import create_app

# 2026-08-02 02:00 UTC == 22:00 EDT on Aug 1 — a normal Hestia evening.
EVENING_UTC = datetime(2026, 8, 2, 2, 0, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, start: datetime = EVENING_UTC):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


class FakeHA:
    """Scriptable HAClient for tests: seeded states, recorded calls,
    controllable failures and command-swallowing."""

    def __init__(self):
        self.connected = False
        self.states: dict[str, EntityState] = {}
        self.calls: list[tuple[str, str, dict]] = []
        self.fail_all = False          # every service call raises HAError
        self.swallow_set_temperature = 0   # next N set_temperature calls are silently dropped
        self.swallow_set_preset_mode = 0   # next N revert calls accepted but not applied
        self.apply_commands = True     # applying updates the entity + fires the state callback
        self._state_cbs = []
        self._conn_cbs = []
        self.seed()

    def seed(self):
        self.set_local("climate.thermostat", "heat", {
            "current_temperature": 68.5, "temperature": 68.0,
            "scheduled_temperature": 68.0, "hvac_action": "idle",
            "preset_mode": "none",
            "schedule": [{"at": "06:00", "temp": 68.0}, {"at": "22:00", "temp": 64.0}],
        })
        self.set_local("climate.dock_pro_blake", "auto", {
            "current_temperature": 79.0, "temperature": 72.0,
            "scheduled_temperature": 72.0, "water_level": "ok",
            "schedule": [{"at": "22:00", "temp": 78.0}, {"at": "03:00", "temp": 68.0}],
        })
        self.set_local("climate.dock_pro_partner", "auto", {
            "current_temperature": 81.0, "temperature": 78.0,
            "scheduled_temperature": 78.0, "water_level": "low",
        })
        self.set_local("person.blake", "home", {})
        self.set_local("sensor.outdoor_temperature", "71.2", {})
        self.set_local("sensor.evening_phase", "dimming",
                       {"sunset": "20:14", "cutoff": "21:30", "sleep_target": "22:30",
                        "progress_pct": 60})
        self.set_local("input_select.evening_mode", "normal", {})

    # -- protocol --

    def on_state_changed(self, cb):
        self._state_cbs.append(cb)

    def on_connection_changed(self, cb):
        self._conn_cbs.append(cb)

    async def start(self):
        self.connected = True
        for cb in self._conn_cbs:
            await cb(True)

    async def stop(self):
        self.connected = False

    async def get_states(self):
        return list(self.states.values())

    async def call_service(self, domain, service, data):
        if self.fail_all:
            raise HAError("fake: HA unreachable")
        self.calls.append((domain, service, dict(data)))
        if domain == "climate" and service == "set_temperature":
            if self.swallow_set_temperature > 0:
                self.swallow_set_temperature -= 1
                return
            if self.apply_commands:
                await self.apply_temperature(data["entity_id"], float(data["temperature"]))
        elif domain == "climate" and service == "set_preset_mode":
            if self.swallow_set_preset_mode > 0:
                self.swallow_set_preset_mode -= 1
                return
            entity = data["entity_id"]
            st = self.states.get(entity)
            if st and self.apply_commands:
                attrs = {**st.attributes,
                         "temperature": st.attributes.get("scheduled_temperature"),
                         "preset_mode": "none"}
                await self.push(entity, st.state, attrs)

    # -- test helpers --

    def set_local(self, entity_id, state, attributes):
        self.states[entity_id] = EntityState(entity_id, state, attributes)

    async def push(self, entity_id, state, attributes):
        st = EntityState(entity_id, state, attributes)
        self.states[entity_id] = st
        for cb in self._state_cbs:
            await cb(st)

    async def apply_temperature(self, entity_id, temperature):
        st = self.states[entity_id]
        await self.push(entity_id, st.state,
                        {**st.attributes, "temperature": temperature,
                         "preset_mode": "temporary_hold"})

    async def set_connected(self, up: bool):
        self.connected = up
        for cb in self._conn_cbs:
            await cb(up)

    def calls_for(self, domain, service):
        return [c for c in self.calls if c[0] == domain and c[1] == service]


def make_settings(**over) -> Settings:
    defaults = dict(
        ha_mode="mock",
        database_url="sqlite+aiosqlite:///:memory:",
        auth_mode="none",
        timezone="America/New_York",
        wake_time="06:30",
        evening_resume_time="06:30",
        expiry_sweep_seconds=3600,      # loop stays quiet; tests drive sweeps
        honeywell_confirm_delay_seconds=0,
        honeywell_max_attempts=3,
        revert_backoff_base_seconds=5,
        revert_backoff_max_seconds=300,
    )
    defaults.update(over)
    return Settings(_env_file=None, **defaults)


@pytest.fixture
async def env(tmp_path):
    clock = FakeClock()
    ha = FakeHA()
    # File-backed SQLite: each session gets its own connection, matching
    # Postgres transaction semantics (shared :memory: connections don't).
    settings = make_settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/hestia-test.db")
    app = create_app(settings, ha_client=ha, clock=clock, serve_static=False)
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield SimpleNamespace(app=app, client=client, ha=ha, clock=clock,
                                  ctx=app.state.ctx)


async def wait_for(predicate, timeout=5.0, interval=0.01):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        result = predicate()
        if result:
            return result
        await asyncio.sleep(interval)
    raise AssertionError("condition not met within timeout")
