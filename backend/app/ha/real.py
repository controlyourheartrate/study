"""Real Home Assistant client.

One WebSocket connection for live state (subscribe once, fan out via the
broker) with REST as fallback for service calls and state fetches while the
socket is down. Reconnects forever with capped exponential backoff + jitter.
Selected with HESTIA_HA_MODE=real.
"""
import asyncio
import contextlib
import json
import logging
import random
from datetime import datetime
from typing import Any

import httpx
import websockets

from .client import ConnectionCallback, EntityState, HAError, StateCallback

log = logging.getLogger("hestia.ha")

WS_COMMAND_TIMEOUT = 10.0


def _parse_entity(raw: dict) -> EntityState:
    last_updated = None
    if raw.get("last_updated"):
        with contextlib.suppress(ValueError):
            last_updated = datetime.fromisoformat(raw["last_updated"])
    return EntityState(
        entity_id=raw["entity_id"],
        state=raw.get("state", "unknown"),
        attributes=raw.get("attributes") or {},
        last_updated=last_updated,
    )


class RealHAClient:
    def __init__(self, url: str, token: str,
                 reconnect_min: float = 1.0, reconnect_max: float = 60.0):
        self.url = url.rstrip("/")
        self.token = token
        self.reconnect_min = reconnect_min
        self.reconnect_max = reconnect_max

        self.connected = False
        self._state_cbs: list[StateCallback] = []
        self._conn_cbs: list[ConnectionCallback] = []
        self._run_task: asyncio.Task | None = None
        self._ws: websockets.WebSocketClientProtocol | None = None
        self._msg_id = 0
        self._futures: dict[int, asyncio.Future] = {}
        self._http = httpx.AsyncClient(
            base_url=self.url, headers={"Authorization": f"Bearer {token}"}, timeout=10.0
        )

    @property
    def _ws_url(self) -> str:
        base = self.url.replace("http://", "ws://").replace("https://", "wss://")
        return f"{base}/api/websocket"

    # ---- HAClient protocol ----

    def on_state_changed(self, cb: StateCallback) -> None:
        self._state_cbs.append(cb)

    def on_connection_changed(self, cb: ConnectionCallback) -> None:
        self._conn_cbs.append(cb)

    async def start(self) -> None:
        self._run_task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._run_task:
            self._run_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._run_task
        if self._ws:
            with contextlib.suppress(Exception):
                await self._ws.close()
        await self._http.aclose()
        self.connected = False

    async def get_states(self) -> list[EntityState]:
        if self.connected and self._ws:
            try:
                result = await self._ws_command({"type": "get_states"})
                return [_parse_entity(raw) for raw in result]
            except HAError:
                pass  # fall through to REST
        return await self._rest_get_states()

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None:
        payload = dict(data)
        entity_id = payload.pop("entity_id", None)
        if self.connected and self._ws:
            msg: dict[str, Any] = {"type": "call_service", "domain": domain,
                                   "service": service, "service_data": payload}
            if entity_id:
                msg["target"] = {"entity_id": entity_id}
            await self._ws_command(msg)
            return
        # REST fallback
        body = dict(payload)
        if entity_id:
            body["entity_id"] = entity_id
        try:
            resp = await self._http.post(f"/api/services/{domain}/{service}", json=body)
        except httpx.HTTPError as e:
            raise HAError(f"HA unreachable: {e}") from e
        if resp.status_code >= 400:
            raise HAError(f"HA rejected {domain}.{service}: {resp.status_code} {resp.text[:200]}")

    # ---- connection loop ----

    async def _run(self) -> None:
        delay = self.reconnect_min
        while True:
            try:
                async with websockets.connect(self._ws_url, ping_interval=20, ping_timeout=10,
                                              max_size=16 * 1024 * 1024) as ws:
                    self._ws = ws
                    await self._authenticate(ws)
                    await self._subscribe(ws)
                    self.connected = True
                    delay = self.reconnect_min
                    # The read loop must be running before anyone issues a
                    # ws command (get_states responses arrive through it).
                    read_task = asyncio.create_task(self._read_loop(ws))
                    try:
                        await self._fire_connection(True)
                        await self._push_initial_states()
                        await read_task
                    finally:
                        read_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await read_task
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("HA websocket down (%s); reconnecting in %.1fs", e, delay)
            self._ws = None
            if self.connected:
                self.connected = False
                await self._fire_connection(False)
            self._fail_pending(HAError("HA websocket disconnected"))
            await asyncio.sleep(delay * random.uniform(0.8, 1.2))
            delay = min(delay * 2, self.reconnect_max)

    async def _authenticate(self, ws) -> None:
        hello = json.loads(await ws.recv())
        if hello.get("type") != "auth_required":
            raise HAError(f"unexpected handshake: {hello.get('type')}")
        await ws.send(json.dumps({"type": "auth", "access_token": self.token}))
        reply = json.loads(await ws.recv())
        if reply.get("type") != "auth_ok":
            raise HAError(f"HA auth failed: {reply.get('message', reply.get('type'))}")

    async def _subscribe(self, ws) -> None:
        self._msg_id += 1
        sub_id = self._msg_id
        await ws.send(json.dumps({"id": sub_id, "type": "subscribe_events",
                                  "event_type": "state_changed"}))
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("id") == sub_id and msg.get("type") == "result":
                if not msg.get("success"):
                    raise HAError(f"subscribe failed: {msg.get('error')}")
                return

    async def _push_initial_states(self) -> None:
        """Full snapshot on every (re)connect so the broker never serves a gap."""
        try:
            for st in await self.get_states():
                await self._fire_state(st)
        except HAError as e:
            log.warning("initial state fetch failed: %s", e)

    async def _read_loop(self, ws) -> None:
        async for raw in ws:
            msg = json.loads(raw)
            mtype = msg.get("type")
            if mtype == "event":
                data = msg.get("event", {}).get("data", {})
                new_state = data.get("new_state")
                if new_state:
                    await self._fire_state(_parse_entity(new_state))
            elif mtype == "result":
                fut = self._futures.pop(msg.get("id"), None)
                if fut and not fut.done():
                    if msg.get("success"):
                        fut.set_result(msg.get("result"))
                    else:
                        err = msg.get("error") or {}
                        fut.set_exception(HAError(err.get("message", "service call failed")))

    async def _ws_command(self, msg: dict) -> Any:
        ws = self._ws
        if ws is None:
            raise HAError("websocket not connected")
        self._msg_id += 1
        msg = {"id": self._msg_id, **msg}
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._futures[self._msg_id] = fut
        try:
            await ws.send(json.dumps(msg))
            return await asyncio.wait_for(fut, WS_COMMAND_TIMEOUT)
        except (asyncio.TimeoutError, websockets.WebSocketException, OSError) as e:
            self._futures.pop(msg["id"], None)
            raise HAError(f"websocket command failed: {e}") from e

    async def _rest_get_states(self) -> list[EntityState]:
        try:
            resp = await self._http.get("/api/states")
        except httpx.HTTPError as e:
            raise HAError(f"HA unreachable: {e}") from e
        if resp.status_code >= 400:
            raise HAError(f"HA /api/states returned {resp.status_code}")
        return [_parse_entity(raw) for raw in resp.json()]

    def _fail_pending(self, exc: Exception) -> None:
        for fut in self._futures.values():
            if not fut.done():
                fut.set_exception(exc)
        self._futures.clear()

    async def _fire_state(self, st: EntityState) -> None:
        for cb in self._state_cbs:
            await cb(st)

    async def _fire_connection(self, up: bool) -> None:
        for cb in self._conn_cbs:
            await cb(up)
