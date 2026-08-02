"""API surface + the backend half of the degradation drill: HA link dies
mid-session, clients see honest last-known state, recovery needs no refresh."""
import asyncio

from .conftest import FakeClock, FakeHA, make_settings

from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from app.main import create_app


async def test_health(env):
    r = await env.client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["ha_connected"] is True


async def test_state_composition(env):
    r = await env.client.get("/api/state")
    assert r.status_code == 200
    house = r.json()
    assert house["ha_connected"] is True
    assert house["climate"]["available"] is True
    assert house["climate"]["current_f"] == 68.5
    sides = {s["key"]: s for s in house["sleep"]}
    assert sides["blake"]["label"] == "Blake"
    assert sides["partner"]["water_low"] is True
    assert house["evening"]["phase"] == "dimming"
    subsystems = {s["key"]: s["status"] for s in house["system"]["subsystems"]}
    assert subsystems["honeywell"] == "ok"


async def test_unavailable_subsystem_is_calm_state_not_error(env):
    await env.ha.push("climate.dock_pro_blake", "unavailable", {})
    await env.ha.push("climate.dock_pro_partner", "unavailable", {})
    r = await env.client.get("/api/state")
    house = r.json()
    sleepme = next(s for s in house["system"]["subsystems"] if s["key"] == "sleepme")
    assert sleepme["status"] == "unavailable"
    assert "native schedule in control" in sleepme["detail"]
    assert all(not s["available"] for s in house["sleep"])


async def test_active_override_appears_in_state(env):
    await env.client.post("/api/overrides/sleep-target", json={"side": "blake", "delta_f": -2})
    r = await env.client.get("/api/state")
    house = r.json()
    assert len(house["active_overrides"]) == 1
    blake = next(s for s in house["sleep"] if s["key"] == "blake")
    assert blake["override"]["kind"] == "sleep_target"
    assert blake["override"]["expires_at"].endswith("Z") or "+" in blake["override"]["expires_at"]


async def test_audit_log_records_events(env):
    r = await env.client.post("/api/overrides/evening", json={"mode": "late"})
    ov_id = r.json()["override"]["id"]
    await env.client.delete(f"/api/overrides/{ov_id}")
    r = await env.client.get("/api/overrides")
    records = r.json()
    assert len(records) == 1
    events = [e["event"] for e in records[0]["events"]]
    assert "issued" in events and "cancel_requested" in events and "reverted" in events
    assert records[0]["issued_by"] == "family"


async def test_degradation_and_recovery_via_broker(env):
    """Kill the HA link mid-session: subscribers get ha_connected=False with a
    truthful as_of; restore: fresh snapshot flows without any client action."""
    broker = env.ctx.broker
    q = broker.subscribe()
    try:
        await env.ha.push("sensor.outdoor_temperature", "70.1", {})
        msg = await asyncio.wait_for(q.get(), 5)
        assert msg["type"] == "house" and msg["house"]["ha_connected"] is True
        as_of_live = msg["house"]["as_of"]

        env.clock.advance(minutes=10)
        await env.ha.set_connected(False)
        msg = await asyncio.wait_for(q.get(), 5)
        assert msg["house"]["ha_connected"] is False
        # as_of must not advance while blind — the UI shows data age honestly
        assert msg["house"]["as_of"] == as_of_live
        # last-known state still present, not blanked
        assert msg["house"]["climate"]["current_f"] is not None

        env.clock.advance(minutes=5)
        await env.ha.set_connected(True)
        msg = await asyncio.wait_for(q.get(), 5)
        assert msg["house"]["ha_connected"] is True
        assert msg["house"]["as_of"] > as_of_live
    finally:
        broker.unsubscribe(q)


async def test_pin_auth_gates_api_and_stamps_audit_log(tmp_path):
    clock, ha = FakeClock(), FakeHA()
    settings = make_settings(auth_mode="pin", family_pin="4321",
                             family_members="Blake,Partner",
                             database_url=f"sqlite+aiosqlite:///{tmp_path}/pin.db")
    app = create_app(settings, ha_client=ha, clock=clock, serve_static=False)
    async with LifespanManager(app):
        async with AsyncClient(transport=ASGITransport(app=app),
                               base_url="http://test") as client:
            assert (await client.get("/api/state")).status_code == 401
            r = await client.post("/api/auth/login", json={"name": "Blake", "pin": "0000"})
            assert r.status_code == 401
            r = await client.post("/api/auth/login", json={"name": "Blake", "pin": "4321"})
            assert r.status_code == 200
            assert (await client.get("/api/state")).status_code == 200
            await client.post("/api/overrides/evening", json={"mode": "late"})
            records = (await client.get("/api/overrides")).json()
            assert records[0]["issued_by"] == "Blake"


def test_ws_rejects_unauthenticated_with_close_code_4401(tmp_path):
    """The 4401 must arrive as a close frame the browser can read — a
    pre-accept close would surface as an opaque 1006."""
    import pytest
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    settings = make_settings(auth_mode="pin", family_pin="9999",
                             database_url=f"sqlite+aiosqlite:///{tmp_path}/ws.db")
    app = create_app(settings, ha_client=FakeHA(), clock=FakeClock(), serve_static=False)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/api/ws") as ws:
                ws.receive_text()
        assert exc.value.code == 4401


async def test_debug_endpoints_absent_outside_mock_mode(env):
    # env uses FakeHA (not MockHAClient) → debug surface must 404
    r = await env.client.post("/api/debug/ha/disconnect")
    assert r.status_code == 404
