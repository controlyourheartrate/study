"""The one thing that must never fail open: every override expires and
actually reverts, even across failures and restarts."""
import asyncio
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models import Override, OverrideKind, OverrideStatus

NY = ZoneInfo("America/New_York")


async def get_override(env, override_id) -> Override:
    async with env.ctx.sessions() as s:
        return await s.get(Override, override_id)


async def all_overrides(env) -> list[Override]:
    async with env.ctx.sessions() as s:
        return list((await s.scalars(select(Override))).all())


# ---- bounds: no path creates an unbounded or oversized hold ----

async def test_climate_hold_duration_bounds_rejected(env):
    for hours in (0.5, 4.5, 24, -1):
        r = await env.client.post("/api/overrides/climate-hold",
                                  json={"target_f": 70, "hours": hours})
        assert r.status_code == 422, hours


async def test_climate_target_bounds_rejected(env):
    for target in (50, 95):
        r = await env.client.post("/api/overrides/climate-hold",
                                  json={"target_f": target, "hours": 2})
        assert r.status_code == 422, target


async def test_sleep_delta_bounds_rejected(env):
    r = await env.client.post("/api/overrides/sleep-target",
                              json={"side": "blake", "delta_f": 15})
    assert r.status_code == 422


async def test_every_kind_gets_bounded_expiry(env):
    await env.client.post("/api/overrides/climate-hold", json={"target_f": 70, "hours": 4})
    await env.client.post("/api/overrides/sleep-target", json={"side": "blake", "delta_f": -2})
    await env.client.post("/api/overrides/evening", json={"mode": "pause"})
    rows = await all_overrides(env)
    assert len(rows) == 3
    for ov in rows:
        assert ov.expires_at is not None
        horizon = ov.expires_at.replace(tzinfo=timezone.utc) - ov.issued_at.replace(tzinfo=timezone.utc)
        assert timedelta(0) < horizon <= timedelta(hours=26), ov.kind


# ---- expiry actually reverts ----

async def test_climate_hold_expires_and_reverts(env):
    r = await env.client.post("/api/overrides/climate-hold", json={"target_f": 70, "hours": 2})
    assert r.status_code == 200
    ov_id = r.json()["id"]

    env.clock.advance(hours=1, minutes=59)
    assert await env.ctx.engine.sweep() == 0  # not due yet
    assert (await get_override(env, ov_id)).status == OverrideStatus.active

    env.clock.advance(minutes=1, seconds=1)
    assert await env.ctx.engine.sweep() == 1
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.expired
    assert ov.completed_at is not None
    resumes = env.ha.calls_for("climate", "set_preset_mode")
    assert resumes and resumes[-1][2] == {"entity_id": "climate.thermostat", "preset_mode": "none"}


async def test_sleep_override_expires_at_wake_time(env):
    # Issued 22:00 EDT Aug 1 → must expire 06:30 EDT Aug 2 (10:30 UTC).
    r = await env.client.post("/api/overrides/sleep-target",
                              json={"side": "blake", "delta_f": -3})
    assert r.status_code == 200
    ov = await get_override(env, r.json()["id"])
    local = ov.expires_at.replace(tzinfo=timezone.utc).astimezone(NY)
    assert (local.hour, local.minute) == (6, 30)
    assert local.date().isoformat() == "2026-08-02"
    # target applied to the dock via HA
    sets = env.ha.calls_for("climate", "set_temperature")
    assert sets[-1][2]["entity_id"] == "climate.dock_pro_blake"
    assert sets[-1][2]["temperature"] == 69.0  # 72 scheduled - 3


async def test_late_evening_expires_at_midnight(env):
    r = await env.client.post("/api/overrides/evening", json={"mode": "late"})
    ov = await get_override(env, r.json()["override"]["id"])
    local = ov.expires_at.replace(tzinfo=timezone.utc).astimezone(NY)
    assert (local.hour, local.minute) == (0, 0)
    assert local.date().isoformat() == "2026-08-02"
    assert env.ha.calls_for("script", "turn_on")[-1][2]["entity_id"] == "script.hestia_late_evening"


async def test_pause_expires_at_resume_time(env):
    r = await env.client.post("/api/overrides/evening", json={"mode": "pause"})
    ov = await get_override(env, r.json()["override"]["id"])
    local = ov.expires_at.replace(tzinfo=timezone.utc).astimezone(NY)
    assert (local.hour, local.minute) == (6, 30)

    env.clock.now = ov.expires_at.replace(tzinfo=timezone.utc) + timedelta(seconds=1)
    await env.ctx.engine.sweep()
    ov = await get_override(env, ov.id)
    assert ov.status == OverrideStatus.expired
    assert env.ha.calls_for("script", "turn_on")[-1][2]["entity_id"] == "script.hestia_evening_resume"


# ---- fail-closed behavior ----

async def test_revert_failure_retries_until_delivered(env):
    r = await env.client.post("/api/overrides/sleep-target",
                              json={"side": "partner", "delta_f": 2})
    ov_id = r.json()["id"]
    env.clock.now = (await get_override(env, ov_id)).expires_at.replace(tzinfo=timezone.utc) \
        + timedelta(seconds=1)

    env.ha.fail_all = True
    await env.ctx.engine.sweep()
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.revert_failed  # never silently expired
    assert ov.revert_attempts == 1
    first_retry_at = ov.next_revert_attempt_at.replace(tzinfo=timezone.utc)
    assert first_retry_at == env.clock.now + timedelta(seconds=5)

    # Before the backoff elapses nothing is retried
    assert await env.ctx.engine.sweep() == 0

    env.clock.advance(seconds=6)
    await env.ctx.engine.sweep()
    ov = await get_override(env, ov_id)
    assert ov.revert_attempts == 2  # exponential backoff continues
    assert ov.next_revert_attempt_at.replace(tzinfo=timezone.utc) == env.clock.now + timedelta(seconds=10)

    # HA comes back → revert lands, override finally closes
    env.ha.fail_all = False
    env.clock.advance(seconds=11)
    await env.ctx.engine.sweep()
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.expired
    assert ov.completed_at is not None


async def test_startup_sweep_reverts_overdue(env):
    """An override that came due while Hestia was down reverts on startup."""
    async with env.ctx.sessions() as s:
        s.add(Override(kind=OverrideKind.climate_hold, target="climate.thermostat",
                       payload={"target_f": 70, "hours": 2}, issued_by="Blake",
                       issued_at=env.clock() - timedelta(hours=3),
                       expires_at=env.clock() - timedelta(hours=1)))
        await s.commit()
    await env.ctx.engine.start()  # simulates process boot
    rows = await all_overrides(env)
    assert rows[0].status == OverrideStatus.expired
    assert env.ha.calls_for("climate", "set_preset_mode")
    await env.ctx.engine.stop()


async def test_cancel_reverts_immediately(env):
    r = await env.client.post("/api/overrides/sleep-target",
                              json={"side": "blake", "delta_f": 3})
    ov_id = r.json()["id"]
    r = await env.client.delete(f"/api/overrides/{ov_id}")
    assert r.status_code == 200
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.cancelled
    assert env.ha.calls_for("climate", "set_preset_mode")[-1][2]["entity_id"] == "climate.dock_pro_blake"


async def test_cancel_with_ha_down_stays_fail_closed(env):
    r = await env.client.post("/api/overrides/sleep-target",
                              json={"side": "blake", "delta_f": 3})
    ov_id = r.json()["id"]
    env.ha.fail_all = True
    r = await env.client.delete(f"/api/overrides/{ov_id}")
    assert r.status_code == 200
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.revert_failed

    env.ha.fail_all = False
    env.clock.advance(seconds=6)
    await env.ctx.engine.sweep()
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.cancelled  # intended final status preserved


# ---- interplay ----

async def test_new_override_supersedes_old(env):
    r1 = await env.client.post("/api/overrides/sleep-target",
                               json={"side": "blake", "delta_f": 2})
    r2 = await env.client.post("/api/overrides/sleep-target",
                               json={"side": "blake", "delta_f": -1})
    first = await get_override(env, r1.json()["id"])
    second = await get_override(env, r2.json()["id"])
    assert first.status == OverrideStatus.superseded
    assert second.status == OverrideStatus.active
    # only one active override remains on this target
    active = [o for o in await all_overrides(env)
              if o.status == OverrideStatus.active and o.target == "blake"]
    assert len(active) == 1


async def test_normal_evening_cancels_active_evening_override(env):
    await env.client.post("/api/overrides/evening", json={"mode": "late"})
    r = await env.client.post("/api/overrides/evening", json={"mode": "normal"})
    assert r.json()["override"] is None
    rows = await all_overrides(env)
    late = next(o for o in rows if (o.payload or {}).get("mode") == "late")
    assert late.status == OverrideStatus.cancelled
    assert env.ha.calls_for("script", "turn_on")[-1][2]["entity_id"] == "script.hestia_normal_evening"


async def test_sleep_override_rejected_when_dock_unavailable(env):
    await env.ha.push("climate.dock_pro_blake", "unavailable", {})
    r = await env.client.post("/api/overrides/sleep-target",
                              json={"side": "blake", "delta_f": -2})
    assert r.status_code == 409
    assert "native schedule" in r.json()["detail"]


async def test_swallowed_revert_stays_fail_closed(env):
    """TCC accepting the revert call is not enough — the override closes only
    when the thermostat's state confirms the hold cleared."""
    r = await env.client.post("/api/overrides/climate-hold", json={"target_f": 70, "hours": 2})
    ov_id = r.json()["id"]
    await asyncio.gather(*env.ctx.commander._tasks, return_exceptions=True)  # hold applied
    env.clock.advance(hours=2, seconds=1)

    env.ha.swallow_set_preset_mode = 1  # call succeeds at HA, device unchanged
    await env.ctx.engine.sweep()
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.revert_failed  # NOT expired
    assert "not confirmed" in (ov.last_error or "")

    env.clock.advance(seconds=6)
    await env.ctx.engine.sweep()  # this revert applies for real
    ov = await get_override(env, ov_id)
    assert ov.status == OverrideStatus.expired
    st = env.ha.states["climate.thermostat"]
    assert st.attributes["preset_mode"] == "none"


async def test_failed_sleep_issue_keeps_target_owned(env):
    """A failed re-issue must neither orphan the previous override's revert
    chain nor leave the possibly-landed command untracked."""
    r1 = await env.client.post("/api/overrides/sleep-target",
                               json={"side": "blake", "delta_f": -3})
    assert r1.status_code == 200

    env.ha.fail_all = True
    r2 = await env.client.post("/api/overrides/sleep-target",
                               json={"side": "blake", "delta_f": 1})
    assert r2.status_code == 502
    first = await get_override(env, r1.json()["id"])
    assert first.status == OverrideStatus.active  # prior owner untouched
    rows = await all_overrides(env)
    second = next(o for o in rows if o.id != first.id)
    assert second.status == OverrideStatus.revert_failed  # in the retry chain

    env.ha.fail_all = False
    await env.ctx.engine.sweep()  # re-asserts the schedule for the ambiguous command
    second = await get_override(env, second.id)
    assert second.status == OverrideStatus.failed
    assert env.ha.calls_for("climate", "set_preset_mode")[-1][2]["entity_id"] == "climate.dock_pro_blake"
    first = await get_override(env, first.id)
    assert first.status == OverrideStatus.active  # still owned until wake


async def test_evening_script_failure_is_fail_closed(env):
    """The bounded row is durable before the script call; a failed call joins
    the revert chain and baseline is re-asserted."""
    env.ha.fail_all = True
    r = await env.client.post("/api/overrides/evening", json={"mode": "late"})
    assert r.status_code == 502
    rows = await all_overrides(env)
    assert len(rows) == 1 and rows[0].status == OverrideStatus.revert_failed

    env.ha.fail_all = False
    await env.ctx.engine.sweep()
    ov = await get_override(env, rows[0].id)
    assert ov.status == OverrideStatus.failed
    assert env.ha.calls_for("script", "turn_on")[-1][2]["entity_id"] == "script.hestia_evening_resume"


async def test_overrides_rejected_while_ha_disconnected(env):
    await env.ha.set_connected(False)
    for path, body in [
        ("/api/overrides/climate-hold", {"target_f": 70, "hours": 2}),
        ("/api/overrides/sleep-target", {"side": "blake", "delta_f": 1}),
        ("/api/overrides/evening", {"mode": "late"}),
    ]:
        r = await env.client.post(path, json=body)
        assert r.status_code == 503, path
