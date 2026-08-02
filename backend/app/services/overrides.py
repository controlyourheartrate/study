"""Override issue / cancel / expiry.

Invariants, enforced here and tested in tests/test_override_expiry.py:
- Every override is created with a server-computed, bounded expires_at.
  No request field can produce an indefinite hold.
- Expiry is fail-closed: once an override is due, the engine keeps attempting
  the revert (capped exponential backoff) until HA confirms the service call.
  An override is never marked done without a delivered revert.
- One active override per (kind, target); a newer one supersedes the older.
"""
import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import Settings
from ..ha.client import HAClient
from ..ha.entities import EntityMap
from ..models import CommandStatus, Override, OverrideEvent, OverrideKind, OverrideStatus
from ..timeutil import Clock, next_local_midnight, next_local_occurrence, parse_hhmm
from .broker import StateBroker
from .honeywell import ClimateCommander

log = logging.getLogger("hestia.overrides")


class OverrideError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class OverrideService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], ha: HAClient,
                 em: EntityMap, settings: Settings, clock: Clock,
                 broker: StateBroker, commander: ClimateCommander):
        self.sessions = sessions
        self.ha = ha
        self.em = em
        self.settings = settings
        self.clock = clock
        self.broker = broker
        self.commander = commander
        self.tz = ZoneInfo(settings.timezone)

    # ---- issuing ----

    async def issue_climate_hold(self, who: str, target_f: float, hours: float) -> Override:
        s = self.settings
        if not (s.climate_hold_min_hours <= hours <= s.climate_hold_max_hours):
            raise OverrideError(
                422, f"hold must be between {s.climate_hold_min_hours:g} and "
                     f"{s.climate_hold_max_hours:g} hours")
        self._require_ha()
        st = self.broker.get(self.em.thermostat)
        if st is not None and not st.available:
            raise OverrideError(409, "thermostat unavailable — native schedule in control")
        now = self.clock()
        expires = now + timedelta(hours=hours)
        async with self.sessions() as session:
            await self._supersede(session, OverrideKind.climate_hold, self.em.thermostat, now, who)
            ov = Override(
                kind=OverrideKind.climate_hold, target=self.em.thermostat,
                payload={"target_f": target_f, "hours": hours},
                issued_by=who, issued_at=now, expires_at=expires,
                command_status=CommandStatus.pending,
            )
            session.add(ov)
            await session.flush()
            self._event(session, ov, now, "issued", {"by": who, "target_f": target_f, "hours": hours})
            await session.commit()
            override_id = ov.id
        self.commander.launch(override_id, self.em.thermostat, target_f)
        self.broker.mark_dirty()
        return ov

    async def issue_sleep_target(self, who: str, side_key: str, delta_f: float) -> Override:
        s = self.settings
        if side_key not in self.em.sleep_sides:
            raise OverrideError(404, f"unknown sleep side '{side_key}'")
        if abs(delta_f) > s.sleep_delta_max_f:
            raise OverrideError(422, f"adjustment limited to ±{s.sleep_delta_max_f:g}°F")
        self._require_ha()
        side = self.em.sleep_sides[side_key]
        st = self.broker.get(side["entity"])
        if st is None or not st.available:
            raise OverrideError(409, "integration unavailable — native schedule in control")
        scheduled = st.attributes.get("scheduled_temperature") or st.attributes.get("temperature")
        if scheduled is None:
            raise OverrideError(409, "no scheduled target known for tonight")
        target = max(s.sleep_target_min_f, min(s.sleep_target_max_f, float(scheduled) + delta_f))
        now = self.clock()
        expires = next_local_occurrence(now, self.tz, parse_hhmm(s.wake_time))
        async with self.sessions() as session:
            await self._supersede(session, OverrideKind.sleep_target, side_key, now, who)
            ov = Override(
                kind=OverrideKind.sleep_target, target=side_key,
                payload={"delta_f": delta_f, "target_f": target, "label": side["label"],
                         "entity": side["entity"]},
                issued_by=who, issued_at=now, expires_at=expires,
            )
            session.add(ov)
            await session.flush()
            self._event(session, ov, now, "issued", {"by": who, "delta_f": delta_f, "target_f": target})
            try:
                await self.ha.call_service("climate", "set_temperature",
                                           {"entity_id": side["entity"], "temperature": target})
            except Exception as e:
                ov.status = OverrideStatus.failed
                ov.completed_at = now
                ov.last_error = str(e)[:500]
                self._event(session, ov, now, "issue_failed", {"error": str(e)[:200]})
                await session.commit()
                self.broker.mark_dirty()
                raise OverrideError(502, f"Sleepme command failed: {e}") from e
            self._event(session, ov, now, "applied", {})
            await session.commit()
        self.broker.mark_dirty()
        return ov

    async def issue_evening(self, who: str, mode: str) -> Override | None:
        self._require_ha()
        now = self.clock()
        scripts = {
            "normal": self.em.script_normal_evening,
            "late": self.em.script_late_evening,
            "pause": self.em.script_evening_pause,
        }
        try:
            await self.ha.call_service("script", "turn_on", {"entity_id": scripts[mode]})
        except Exception as e:
            raise OverrideError(502, f"Evening scene failed: {e}") from e

        async with self.sessions() as session:
            if mode == "normal":
                # Baseline restored: cancel any evening override without a revert
                # call — the normal-evening script IS the revert.
                for prev in await self._active_rows(session, OverrideKind.evening, "evening"):
                    prev.status = OverrideStatus.cancelled
                    prev.completed_at = now
                    self._event(session, prev, now, "cancelled",
                                {"by": who, "reason": "normal evening restored"})
                ov = Override(
                    kind=OverrideKind.evening, target="evening",
                    payload={"mode": "normal"}, issued_by=who, issued_at=now,
                    expires_at=now, status=OverrideStatus.expired, completed_at=now,
                )
                session.add(ov)
                await session.flush()
                self._event(session, ov, now, "issued", {"by": who, "mode": "normal"})
                await session.commit()
                self.broker.mark_dirty()
                return None

            expires = (next_local_midnight(now, self.tz) if mode == "late"
                       else next_local_occurrence(now, self.tz,
                                                  parse_hhmm(self.settings.evening_resume_time)))
            await self._supersede(session, OverrideKind.evening, "evening", now, who)
            ov = Override(
                kind=OverrideKind.evening, target="evening",
                payload={"mode": mode}, issued_by=who, issued_at=now, expires_at=expires,
            )
            session.add(ov)
            await session.flush()
            self._event(session, ov, now, "issued", {"by": who, "mode": mode})
            await session.commit()
        self.broker.mark_dirty()
        return ov

    # ---- cancel / revert / sweep ----

    async def cancel(self, override_id: int, who: str) -> Override:
        now = self.clock()
        async with self.sessions() as session:
            ov = await session.get(Override, override_id)
            if ov is None:
                raise OverrideError(404, "override not found")
            if ov.status not in (OverrideStatus.active, OverrideStatus.revert_failed):
                raise OverrideError(409, f"override is already {ov.status.value}")
            ov.payload = {**(ov.payload or {}), "final_status": OverrideStatus.cancelled.value}
            ov.expires_at = min(ov.expires_at, now)
            self._event(session, ov, now, "cancel_requested", {"by": who})
            await self._attempt_revert(session, ov, now)
            await session.commit()
            result = ov
        self.broker.mark_dirty()
        return result

    async def sweep(self) -> int:
        """Revert everything due. Called by the engine loop, on startup, and
        whenever a command failure needs an immediate revert."""
        now = self.clock()
        async with self.sessions() as session:
            due = (await session.scalars(
                select(Override).where(or_(
                    (Override.status == OverrideStatus.active) & (Override.expires_at <= now),
                    (Override.status == OverrideStatus.revert_failed)
                    & ((Override.next_revert_attempt_at.is_(None))
                       | (Override.next_revert_attempt_at <= now)),
                ))
            )).all()
            for ov in due:
                await self._attempt_revert(session, ov, now)
            await session.commit()
        if due:
            self.broker.mark_dirty()
        return len(due)

    def _revert_call(self, ov: Override) -> tuple[str, str, dict]:
        if ov.kind == OverrideKind.climate_hold:
            return "climate", "set_preset_mode", {"entity_id": ov.target, "preset_mode": "none"}
        if ov.kind == OverrideKind.sleep_target:
            entity = (ov.payload or {}).get("entity") or self.em.sleep_sides[ov.target]["entity"]
            return "climate", "set_preset_mode", {"entity_id": entity, "preset_mode": "none"}
        return "script", "turn_on", {"entity_id": self.em.script_evening_resume}

    async def _attempt_revert(self, session: AsyncSession, ov: Override, now: datetime) -> None:
        final = OverrideStatus((ov.payload or {}).get("final_status", OverrideStatus.expired.value))
        domain, service, data = self._revert_call(ov)
        try:
            await self.ha.call_service(domain, service, data)
        except Exception as e:
            s = self.settings
            ov.revert_attempts += 1
            ov.status = OverrideStatus.revert_failed
            delay = min(s.revert_backoff_base_seconds * (2 ** (ov.revert_attempts - 1)),
                        s.revert_backoff_max_seconds)
            ov.next_revert_attempt_at = now + timedelta(seconds=delay)
            ov.last_error = str(e)[:500]
            self._event(session, ov, now, "revert_error",
                        {"attempt": ov.revert_attempts, "retry_in_s": delay, "error": str(e)[:200]})
            log.warning("revert of override %s failed (attempt %s): %s", ov.id, ov.revert_attempts, e)
            return
        ov.status = final
        ov.completed_at = now
        ov.next_revert_attempt_at = None
        self._event(session, ov, now, "reverted", {"final": final.value})

    # ---- queries ----

    async def active(self) -> list[Override]:
        async with self.sessions() as session:
            rows = (await session.scalars(
                select(Override)
                .where(Override.status.in_([OverrideStatus.active, OverrideStatus.revert_failed]))
                .order_by(Override.issued_at.desc())
            )).all()
        return list(rows)

    async def count_revert_alerts(self) -> int:
        async with self.sessions() as session:
            return (await session.scalar(
                select(func.count(Override.id))
                .where(Override.status == OverrideStatus.revert_failed))) or 0

    async def records(self, limit: int = 50) -> list[Override]:
        from sqlalchemy.orm import selectinload
        async with self.sessions() as session:
            rows = (await session.scalars(
                select(Override).options(selectinload(Override.events))
                .order_by(Override.issued_at.desc()).limit(limit)
            )).all()
        return list(rows)

    # ---- helpers ----

    def _require_ha(self) -> None:
        if not self.broker.ha_connected:
            raise OverrideError(503, "Home Assistant unreachable — try again shortly")

    async def _active_rows(self, session: AsyncSession, kind: OverrideKind,
                           target: str) -> list[Override]:
        return list((await session.scalars(
            select(Override).where(
                Override.kind == kind, Override.target == target,
                Override.status.in_([OverrideStatus.active, OverrideStatus.revert_failed]))
        )).all())

    async def _supersede(self, session: AsyncSession, kind: OverrideKind,
                         target: str, now: datetime, who: str) -> None:
        for prev in await self._active_rows(session, kind, target):
            prev.status = OverrideStatus.superseded
            prev.completed_at = now
            self._event(session, prev, now, "superseded", {"by": who})

    def _event(self, session: AsyncSession, ov: Override, at: datetime,
               event: str, detail: dict) -> None:
        session.add(OverrideEvent(override_id=ov.id, at=at, event=event, detail=detail))


class OverrideEngine:
    """Background loop that makes expiry actually happen."""

    def __init__(self, service: OverrideService, settings: Settings):
        self.service = service
        self.interval = settings.expiry_sweep_seconds
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    async def sweep(self) -> int:
        async with self._lock:  # loop + triggered sweeps must not double-revert
            return await self.service.sweep()

    async def start(self) -> None:
        # Startup sweep first: anything that came due while Hestia was down
        # reverts before we serve a single request.
        try:
            await self.sweep()
        except Exception:
            log.exception("startup sweep failed")
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.sweep()
            except Exception:  # the expiry loop must survive anything
                log.exception("override sweep failed")
