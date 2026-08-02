"""StateBroker: subscribe to HA once, fan out to every connected client.

Keeps the latest entity states in memory, tracks HA link health, and pushes a
freshly composed HouseState to all UI WebSocket clients (throttled, latest
wins). Clients never poll HA.
"""
import asyncio
import contextlib
import logging
from datetime import datetime
from typing import Awaitable, Callable

from ..ha.client import EntityState, HAClient, HAError
from ..timeutil import Clock

log = logging.getLogger("hestia.broker")

THROTTLE_SECONDS = 0.25


class StateBroker:
    def __init__(self, ha: HAClient, clock: Clock):
        self.ha = ha
        self.clock = clock
        self.states: dict[str, EntityState] = {}
        self.ha_connected = False
        self.last_event_at: datetime | None = None
        self._clients: set[asyncio.Queue] = set()
        self._dirty = asyncio.Event()
        self._task: asyncio.Task | None = None
        # Set by app wiring: composes the full HouseState (needs DB access).
        self.composer: Callable[[], Awaitable[dict]] | None = None

        ha.on_state_changed(self._on_state)
        ha.on_connection_changed(self._on_connection)

    async def start(self) -> None:
        self._task = asyncio.create_task(self._broadcast_loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def get(self, entity_id: str) -> EntityState | None:
        return self.states.get(entity_id)

    @property
    def as_of(self) -> datetime:
        return self.last_event_at or self.clock()

    # ---- HA callbacks ----

    async def _on_state(self, st: EntityState) -> None:
        self.states[st.entity_id] = st
        self.last_event_at = self.clock()
        self.mark_dirty()

    async def _on_connection(self, up: bool) -> None:
        self.ha_connected = up
        if up:
            try:
                for st in await self.ha.get_states():
                    self.states[st.entity_id] = st
                self.last_event_at = self.clock()
            except HAError as e:
                log.warning("state refresh after reconnect failed: %s", e)
        self.mark_dirty()

    def mark_dirty(self) -> None:
        """Request a broadcast; override/command changes call this too."""
        self._dirty.set()

    # ---- client fan-out ----

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1)
        self._clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._clients.discard(q)

    async def compose(self) -> dict:
        if self.composer is None:
            return {}
        return await self.composer()

    async def _broadcast_loop(self) -> None:
        while True:
            await self._dirty.wait()
            self._dirty.clear()
            await asyncio.sleep(THROTTLE_SECONDS)  # coalesce bursts
            self._dirty.clear()
            try:
                payload = {"type": "house", "house": await self.compose()}
            except Exception:
                log.exception("failed to compose house state")
                self._dirty.set()  # the requested broadcast must not be lost
                await asyncio.sleep(1.0)
                continue
            for q in list(self._clients):
                if q.full():  # latest wins; a slow phone never backs up the broker
                    with contextlib.suppress(asyncio.QueueEmpty):
                        q.get_nowait()
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(payload)
