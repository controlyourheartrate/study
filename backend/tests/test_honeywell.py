"""Honeywell confirm-and-retry: TCC drops commands, so nothing is trusted
until the thermostat reports the new setpoint."""
import asyncio

from app.models import CommandStatus, Override, OverrideStatus


async def wait_commander_idle(env):
    tasks = list(env.ctx.commander._tasks)
    if tasks:
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=5)


async def get_override(env, override_id) -> Override:
    async with env.ctx.sessions() as s:
        return await s.get(Override, override_id)


async def get_events(env, override_id) -> list[str]:
    from sqlalchemy import select
    from app.models import OverrideEvent
    async with env.ctx.sessions() as s:
        rows = (await s.scalars(select(OverrideEvent)
                                .where(OverrideEvent.override_id == override_id)
                                .order_by(OverrideEvent.id))).all()
        return [e.event for e in rows]


async def test_confirmed_first_attempt(env):
    r = await env.client.post("/api/overrides/climate-hold", json={"target_f": 70, "hours": 2})
    assert r.status_code == 200
    await wait_commander_idle(env)
    ov = await get_override(env, r.json()["id"])
    assert ov.command_status == CommandStatus.confirmed
    assert ov.command_attempts == 1
    assert ov.status == OverrideStatus.active
    assert len(env.ha.calls_for("climate", "set_temperature")) == 1


async def test_swallowed_command_retried_then_confirmed(env):
    env.ha.swallow_set_temperature = 1  # TCC eats the first command
    r = await env.client.post("/api/overrides/climate-hold", json={"target_f": 71, "hours": 1})
    await wait_commander_idle(env)
    ov = await get_override(env, r.json()["id"])
    assert ov.command_status == CommandStatus.confirmed
    assert ov.command_attempts == 2
    assert len(env.ha.calls_for("climate", "set_temperature")) == 2
    events = await get_events(env, ov.id)
    assert events.count("command_sent") == 2
    assert "confirmed" in events


async def test_never_confirmed_surfaces_failure_and_reverts(env):
    env.ha.swallow_set_temperature = 99  # TCC never applies anything
    r = await env.client.post("/api/overrides/climate-hold", json={"target_f": 72, "hours": 3})
    await wait_commander_idle(env)
    ov = await get_override(env, r.json()["id"])
    assert ov.command_status == CommandStatus.failed
    assert ov.command_attempts == 3
    # fail-closed: the failed hold is closed out via a revert, not left active
    assert ov.status == OverrideStatus.failed
    assert ov.last_error
    resumes = env.ha.calls_for("climate", "set_preset_mode")
    assert resumes and resumes[-1][2]["entity_id"] == "climate.thermostat"
    events = await get_events(env, ov.id)
    assert "command_failed" in events and "reverted" in events


async def test_confirm_via_state_feed_tolerance(env):
    """A reported setpoint within 0.5°F counts as confirmed."""
    env.ha.apply_commands = False
    r = await env.client.post("/api/overrides/climate-hold", json={"target_f": 70, "hours": 2})
    # thermostat reports 70.4 (TCC rounding) — close enough
    await env.ha.push("climate.thermostat", "heat",
                      {**env.ha.states["climate.thermostat"].attributes, "temperature": 70.4})
    await wait_commander_idle(env)
    ov = await get_override(env, r.json()["id"])
    assert ov.command_status == CommandStatus.confirmed


async def test_cancelled_mid_flight_stops_retrying(env):
    env.ha.swallow_set_temperature = 99
    slow = asyncio.Event()

    async def slow_sleeper(_seconds):
        await slow.wait()

    env.ctx.commander.sleeper = slow_sleeper
    r = await env.client.post("/api/overrides/climate-hold", json={"target_f": 70, "hours": 2})
    ov_id = r.json()["id"]
    await env.client.delete(f"/api/overrides/{ov_id}")  # cancel while confirm pending
    slow.set()
    await wait_commander_idle(env)
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.cancelled
    # commander must not have kept hammering after cancellation
    assert len(env.ha.calls_for("climate", "set_temperature")) == 1
