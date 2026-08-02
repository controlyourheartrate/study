"""Daily state snapshots for Hestia's own history views.

One curated HouseState per day, written after the configured local time.
Deliberately tiny — HA's recorder owns real history.
"""
import asyncio
import contextlib
import logging
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import Settings
from ..models import Snapshot
from ..timeutil import Clock, parse_hhmm
from .broker import StateBroker

log = logging.getLogger("hestia.snapshots")

CHECK_SECONDS = 600


class SnapshotService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], broker: StateBroker,
                 settings: Settings, clock: Clock):
        self.sessions = sessions
        self.broker = broker
        self.settings = settings
        self.clock = clock
        self.tz = ZoneInfo(settings.timezone)
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        while True:
            try:
                await self.maybe_snapshot()
            except Exception:
                log.exception("snapshot attempt failed")
            await asyncio.sleep(CHECK_SECONDS)

    async def maybe_snapshot(self) -> bool:
        local = self.clock().astimezone(self.tz)
        if local.time() < parse_hhmm(self.settings.snapshot_local_time):
            return False
        async with self.sessions() as session:
            exists = await session.scalar(select(Snapshot).where(Snapshot.day == local.date()))
            if exists:
                return False
            payload = await self.broker.compose()
            session.add(Snapshot(day=local.date(), taken_at=self.clock(), payload=payload))
            await session.commit()
        return True

    async def list(self, days: int = 14) -> list[Snapshot]:
        async with self.sessions() as session:
            rows = (await session.scalars(
                select(Snapshot).order_by(Snapshot.day.desc()).limit(days))).all()
        return list(rows)
