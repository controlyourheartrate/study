"""The mock is the demo backbone — verify its contract, including the calm
unavailable states and the degradation-drill hooks."""
import asyncio

import pytest

from app.ha.client import HAError
from app.ha.entities import EntityMap
from app.ha.mock import MockHAClient


@pytest.fixture
async def mock():
    client = MockHAClient(EntityMap(), tick_seconds=3600, apply_delay=0.01,
                          flaky_honeywell=True, auto_flap=False)
    await client.start()
    yield client
    await client.stop()


async def test_seeds_full_house(mock):
    states = {s.entity_id: s for s in await mock.get_states()}
    assert "climate.thermostat" in states
    assert "climate.dock_pro_blake" in states
    assert "sensor.evening_phase" in states
    assert states["climate.dock_pro_partner"].attributes["water_level"] == "low"
    assert all(s.available for s in states.values())


async def test_flaky_honeywell_swallows_then_applies(mock):
    # 1st command of every 3 is swallowed — mirrors real TCC behavior
    await mock.call_service("climate", "set_temperature",
                            {"entity_id": "climate.thermostat", "temperature": 71})
    await asyncio.sleep(0.05)
    st = (await mock.get_states_dict())["climate.thermostat"]
    assert st.attributes["temperature"] != 71

    await mock.call_service("climate", "set_temperature",
                            {"entity_id": "climate.thermostat", "temperature": 71})
    await asyncio.sleep(0.05)
    st = (await mock.get_states_dict())["climate.thermostat"]
    assert st.attributes["temperature"] == 71
    assert st.attributes["preset_mode"] == "temporary_hold"


async def test_resume_schedule_restores_scheduled_target(mock):
    await mock.call_service("climate", "set_temperature",
                            {"entity_id": "climate.dock_pro_blake", "temperature": 66})
    await asyncio.sleep(0.05)
    await mock.call_service("climate", "set_preset_mode",
                            {"entity_id": "climate.dock_pro_blake", "preset_mode": "none"})
    st = (await mock.get_states_dict())["climate.dock_pro_blake"]
    assert st.attributes["temperature"] == st.attributes["scheduled_temperature"]
    assert st.attributes.get("hold") is False


async def test_sever_and_restore(mock):
    conn_log = []

    async def on_conn(up):
        conn_log.append(up)

    mock.on_connection_changed(on_conn)
    await mock.debug_sever()
    assert mock.connected is False
    with pytest.raises(HAError):
        await mock.get_states()
    with pytest.raises(HAError):
        await mock.call_service("script", "turn_on", {"entity_id": "script.hestia_late_evening"})
    await mock.debug_restore()
    assert mock.connected is True
    assert conn_log == [False, True]
    assert len(await mock.get_states()) > 0


async def test_subsystem_unavailability(mock):
    await mock.debug_set_subsystem("sleepme", False)
    states = await mock.get_states_dict()
    assert states["climate.dock_pro_blake"].state == "unavailable"
    assert states["climate.dock_pro_partner"].state == "unavailable"
    with pytest.raises(HAError):
        await mock.call_service("climate", "set_temperature",
                                {"entity_id": "climate.dock_pro_blake", "temperature": 70})
    await mock.debug_set_subsystem("sleepme", True)
    states = await mock.get_states_dict()
    assert states["climate.dock_pro_blake"].available


async def test_evening_scripts_drive_mode(mock):
    await mock.call_service("script", "turn_on", {"entity_id": "script.hestia_late_evening"})
    assert (await mock.get_states_dict())["input_select.evening_mode"].state == "late"
    await mock.call_service("script", "turn_on", {"entity_id": "script.hestia_evening_pause"})
    assert (await mock.get_states_dict())["input_select.evening_mode"].state == "paused"
    await mock.call_service("script", "turn_on", {"entity_id": "script.hestia_normal_evening"})
    assert (await mock.get_states_dict())["input_select.evening_mode"].state == "normal"
