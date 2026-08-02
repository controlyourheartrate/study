"""Compose the server-side HouseState the UI consumes.

All entity-id knowledge stays here and in EntityMap; the frontend only ever
sees typed view models.
"""
from datetime import datetime

from ..ha.client import EntityState
from ..ha.entities import EntityMap
from ..models import Override, OverrideKind
from ..schemas import (ClimateView, EveningView, HouseState, LightView, OverrideInfo,
                       PersonView, SchedulePoint, SleepSideView, SubsystemView, SystemView)

SUBSYSTEM_LABELS = {
    "caseta": "Caséta lighting",
    "honeywell": "Honeywell thermostat",
    "sleepme": "Sleepme Dock Pros",
    "unifi": "UniFi gateway",
    "alexa": "Alexa / Nabu Casa",
}


def override_label(ov: Override) -> str:
    p = ov.payload or {}
    if ov.kind == OverrideKind.climate_hold:
        return f"Hold {p.get('target_f', '?')}° for {p.get('hours', '?')}h"
    if ov.kind == OverrideKind.sleep_target:
        delta = p.get("delta_f", 0)
        sign = "+" if delta >= 0 else ""
        return f"{p.get('label', ov.target)} tonight {sign}{delta}°"
    mode = p.get("mode", "?")
    return {"late": "Late Evening", "pause": "Paused Until Tomorrow",
            "normal": "Normal Evening"}.get(mode, mode)


def override_info(ov: Override) -> OverrideInfo:
    return OverrideInfo(
        id=ov.id, kind=ov.kind, target=ov.target, label=override_label(ov),
        payload=ov.payload or {}, issued_by=ov.issued_by, issued_at=ov.issued_at,
        expires_at=ov.expires_at, status=ov.status,
        command_status=ov.command_status, command_attempts=ov.command_attempts,
    )


def _num(st: EntityState | None, attr: str | None = None) -> float | None:
    if st is None or not st.available:
        return None
    try:
        return float(st.attributes[attr]) if attr else float(st.state)
    except (KeyError, TypeError, ValueError):
        return None


def _schedule(st: EntityState | None) -> list[SchedulePoint]:
    if st is None:
        return []
    raw = st.attributes.get("schedule") or []
    out = []
    for point in raw:
        try:
            out.append(SchedulePoint(at=point["at"], temp=float(point["temp"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def build_house_state(states: dict[str, EntityState], em: EntityMap,
                      active: list[Override], ha_connected: bool,
                      as_of: datetime, revert_alerts: int) -> HouseState:
    get = states.get

    by_kind_target: dict[tuple[OverrideKind, str], OverrideInfo] = {}
    infos = []
    for ov in active:
        info = override_info(ov)
        infos.append(info)
        by_kind_target[(ov.kind, ov.target)] = info

    lights = []
    for entity_id, name in em.lights.items():
        st = get(entity_id)
        on = bool(st and st.available and st.state == "on")
        pct = None
        if on and st.attributes.get("brightness") is not None:
            pct = round(float(st.attributes["brightness"]) / 255 * 100)
        lights.append(LightView(entity_id=entity_id, name=name, on=on, brightness_pct=pct))

    th = get(em.thermostat)
    th_available = bool(th and th.available)
    climate = ClimateView(
        available=th_available,
        mode=th.state if th_available else None,
        hvac_action=th.attributes.get("hvac_action") if th_available else None,
        current_f=_num(th, "current_temperature"),
        target_f=_num(th, "temperature"),
        scheduled_f=_num(th, "scheduled_temperature"),
        schedule=_schedule(th) if th_available else [],
        away=bool(th and th.attributes.get("away")),
        hold=by_kind_target.get((OverrideKind.climate_hold, em.thermostat)),
    )

    sleep = []
    for key, side in em.sleep_sides.items():
        st = get(side["entity"])
        available = bool(st and st.available)
        sleep.append(SleepSideView(
            key=key, label=side["label"], available=available,
            current_f=_num(st, "current_temperature"),
            target_f=_num(st, "temperature"),
            scheduled_f=_num(st, "scheduled_temperature"),
            water_low=bool(st and st.attributes.get("water_level") == "low"),
            schedule=_schedule(st) if available else [],
            override=by_kind_target.get((OverrideKind.sleep_target, key)),
        ))

    people = []
    for entity_id, name in em.people.items():
        st = get(entity_id)
        people.append(PersonView(name=name, home=bool(st and st.state == "home")))

    ph = get(em.evening_phase)
    mode_st = get(em.evening_mode)
    evening_ov = next((i for i in infos if i.kind == OverrideKind.evening), None)
    evening = EveningView(
        phase=ph.state if ph and ph.available else "unknown",
        mode=mode_st.state if mode_st and mode_st.available else "normal",
        sunset=ph.attributes.get("sunset") if ph else None,
        cutoff=ph.attributes.get("cutoff") if ph else None,
        sleep_target=ph.attributes.get("sleep_target") if ph else None,
        progress_pct=int(ph.attributes.get("progress_pct") or 0) if ph and ph.available else 0,
        override=evening_ov,
    )

    subsystem_entities = {
        "caseta": list(em.lights),
        "honeywell": [em.thermostat],
        "sleepme": [s["entity"] for s in em.sleep_sides.values()],
        "unifi": [em.unifi_presence],
        "alexa": [em.cloud_link],
    }
    subsystems = []
    for key, entities in subsystem_entities.items():
        known = [get(e) for e in entities]
        present = [s for s in known if s is not None]
        if not ha_connected or not present:
            status, detail = "unknown", "no data from Home Assistant"
        elif all(s.available for s in present):
            status, detail = "ok", "responding"
        else:
            n_down = sum(1 for s in present if not s.available)
            status = "unavailable"
            detail = ("integration unavailable — native schedule in control"
                      if key in ("sleepme", "honeywell")
                      else f"{n_down}/{len(present)} entities unavailable")
        subsystems.append(SubsystemView(key=key, label=SUBSYSTEM_LABELS[key],
                                        status=status, detail=detail))

    backup = get(em.last_backup)
    system = SystemView(
        ha_connected=ha_connected,
        subsystems=subsystems,
        pi_cpu_pct=_num(get(em.pi_cpu)),
        pi_mem_pct=_num(get(em.pi_memory)),
        pi_temp_c=_num(get(em.pi_temp)),
        last_backup=backup.state if backup and backup.available else None,
        revert_alerts=revert_alerts,
    )

    return HouseState(
        as_of=as_of,
        ha_connected=ha_connected,
        lights_on=sum(1 for l in lights if l.on),
        lights_total=len(lights),
        lights=lights,
        indoor_f=_num(get(em.indoor_temp)) or climate.current_f,
        outdoor_f=_num(get(em.outdoor_temp)),
        climate=climate,
        sleep=sleep,
        people=people,
        evening=evening,
        system=system,
        active_overrides=infos,
    )
