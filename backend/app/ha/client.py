"""The thin HA client interface.

Hestia talks to Home Assistant and nothing else. Both implementations —
RealHAClient (WebSocket + REST fallback) and MockHAClient (scenario replay) —
satisfy this protocol; app startup picks one from HESTIA_HA_MODE.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Protocol, runtime_checkable


@dataclass
class EntityState:
    entity_id: str
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)
    last_updated: datetime | None = None

    @property
    def available(self) -> bool:
        return self.state not in ("unavailable", "unknown")


class HAError(Exception):
    """A service call or state fetch failed (HA unreachable or rejected it)."""


StateCallback = Callable[[EntityState], Awaitable[None]]
ConnectionCallback = Callable[[bool], Awaitable[None]]


@runtime_checkable
class HAClient(Protocol):
    connected: bool

    def on_state_changed(self, cb: StateCallback) -> None: ...

    def on_connection_changed(self, cb: ConnectionCallback) -> None: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def get_states(self) -> list[EntityState]: ...

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None: ...
