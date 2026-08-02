"""Honeywell confirm-and-retry.

The Total Connect Comfort cloud silently drops commands, so a thermostat
set is never trusted until the entity's reported target matches. Issue →
wait → verify → retry (bounded) → surface failure honestly. On final failure
the override is marked due immediately so the expiry engine clears any
half-applied hold — a failed command must not leave an orphaned hold behind.
"""
import asyncio
import contextlib
import logging
from typing import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import Settings
from ..ha.client import HAClient
from ..models import CommandStatus, Override, OverrideEvent, OverrideStatus
from ..timeutil import Clock
from .broker import StateBroker

log = logging.getLogger("hestia.honeywell")

CONFIRM_TOLERANCE_F = 0.5


class ClimateCommander:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], ha: HAClient,
                 settings: Settings, broker: StateBroker, clock: Clock,
                 sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.sessions = sessions
        self.ha = ha
        self.settings = settings
        self.broker = broker
        self.clock = clock
        self.sleeper = sleeper
        # Wired to OverrideEngine.sweep by the app so a failed command
        # triggers an immediate revert instead of waiting for the next tick.
        self.trigger_sweep: Callable[[], Awaitable[int]] | None = None
        self._tasks: set[asyncio.Task] = set()
        self._by_override: dict[int, asyncio.Task] = {}

    def launch(self, override_id: int, entity_id: str, target_f: float) -> None:
        task = asyncio.create_task(self.set_and_confirm(override_id, entity_id, target_f))
        self._tasks.add(task)
        self._by_override[override_id] = task
        def _done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            if self._by_override.get(override_id) is t:
                del self._by_override[override_id]
        task.add_done_callback(_done)

    async def abort(self, override_id: int) -> None:
        """Stop the confirm-and-retry loop for an override so no further
        set_temperature can be sent after its revert. Safe to call from the
        loop's own failure path (never cancels the current task)."""
        task = self._by_override.get(override_id)
        if task is None or task is asyncio.current_task():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def set_and_confirm(self, override_id: int, entity_id: str, target_f: float) -> bool:
        max_attempts = self.settings.honeywell_max_attempts
        for attempt in range(1, max_attempts + 1):
            live = await self._mark_attempt(override_id, attempt)
            if not live:
                return False  # cancelled or superseded while we were working
            try:
                await self.ha.call_service("climate", "set_temperature",
                                           {"entity_id": entity_id, "temperature": target_f})
            except Exception as e:
                await self._record_event(override_id, "command_error",
                                         {"attempt": attempt, "error": str(e)[:200]})
            await self.sleeper(self.settings.honeywell_confirm_delay_seconds)
            if self._confirmed(entity_id, target_f):
                await self._finish(override_id, CommandStatus.confirmed,
                                   "confirmed", {"attempt": attempt})
                return True
        await self._fail(override_id)
        return False

    def _confirmed(self, entity_id: str, target_f: float) -> bool:
        st = self.broker.get(entity_id)
        if st is None or not st.available:
            return False
        reported = st.attributes.get("temperature")
        try:
            return abs(float(reported) - target_f) <= CONFIRM_TOLERANCE_F
        except (TypeError, ValueError):
            return False

    async def _mark_attempt(self, override_id: int, attempt: int) -> bool:
        async with self.sessions() as session:
            ov = await session.get(Override, override_id)
            if ov is None or ov.status != OverrideStatus.active:
                return False
            ov.command_status = CommandStatus.pending if attempt == 1 else CommandStatus.retrying
            ov.command_attempts = attempt
            session.add(OverrideEvent(override_id=override_id, at=self.clock(),
                                      event="command_sent", detail={"attempt": attempt}))
            await session.commit()
        self.broker.mark_dirty()
        return True

    async def _finish(self, override_id: int, status: CommandStatus,
                      event: str, detail: dict) -> None:
        async with self.sessions() as session:
            ov = await session.get(Override, override_id)
            if ov is None or ov.status != OverrideStatus.active:
                return
            ov.command_status = status
            session.add(OverrideEvent(override_id=override_id, at=self.clock(),
                                      event=event, detail=detail))
            await session.commit()
        self.broker.mark_dirty()

    async def _fail(self, override_id: int) -> None:
        now = self.clock()
        async with self.sessions() as session:
            ov = await session.get(Override, override_id)
            if ov is None or ov.status != OverrideStatus.active:
                return
            ov.command_status = CommandStatus.failed
            ov.payload = {**(ov.payload or {}), "final_status": OverrideStatus.failed.value}
            ov.expires_at = min(ov.expires_at, now)  # due now → engine reverts it
            ov.last_error = "setpoint never confirmed by thermostat"
            session.add(OverrideEvent(
                override_id=override_id, at=now, event="command_failed",
                detail={"attempts": self.settings.honeywell_max_attempts}))
            await session.commit()
        log.warning("honeywell command for override %s failed after %s attempts",
                    override_id, self.settings.honeywell_max_attempts)
        self.broker.mark_dirty()
        if self.trigger_sweep:
            with contextlib.suppress(Exception):
                await self.trigger_sweep()

    async def _record_event(self, override_id: int, event: str, detail: dict) -> None:
        async with self.sessions() as session:
            session.add(OverrideEvent(override_id=override_id, at=self.clock(),
                                      event=event, detail=detail))
            await session.commit()
