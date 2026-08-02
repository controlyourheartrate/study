"""RealHAClient against a scripted fake Home Assistant WebSocket server:
auth handshake, state subscription, reconnect with backoff, REST fallback."""
import asyncio
import contextlib
import json

import httpx
import pytest
import websockets

from app.ha.client import HAError
from app.ha.real import RealHAClient

TOKEN = "test-token"


class FakeHAServer:
    def __init__(self, accept_auth: bool = True):
        self.accept_auth = accept_auth
        self.connections = 0
        self.server = None
        self.sockets: set = set()
        self.received: list[dict] = []

    async def start(self):
        self.server = await websockets.serve(self._handler, "127.0.0.1", 0)
        port = self.server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def drop_all(self):
        for ws in list(self.sockets):
            await ws.close()

    async def _handler(self, ws):
        self.connections += 1
        self.sockets.add(ws)
        try:
            await ws.send(json.dumps({"type": "auth_required", "ha_version": "2026.7"}))
            auth = json.loads(await ws.recv())
            assert auth["access_token"] == TOKEN
            if not self.accept_auth:
                await ws.send(json.dumps({"type": "auth_invalid", "message": "bad token"}))
                await ws.close()
                return
            await ws.send(json.dumps({"type": "auth_ok", "ha_version": "2026.7"}))
            async for raw in ws:
                msg = json.loads(raw)
                self.received.append(msg)
                if msg["type"] == "subscribe_events":
                    await ws.send(json.dumps({"id": msg["id"], "type": "result",
                                              "success": True, "result": None}))
                elif msg["type"] == "get_states":
                    await ws.send(json.dumps({
                        "id": msg["id"], "type": "result", "success": True,
                        "result": [{"entity_id": "climate.thermostat", "state": "heat",
                                    "attributes": {"temperature": 68.0},
                                    "last_updated": "2026-08-01T22:00:00+00:00"}],
                    }))
                elif msg["type"] == "call_service":
                    await ws.send(json.dumps({"id": msg["id"], "type": "result",
                                              "success": True, "result": {}}))
        finally:
            self.sockets.discard(ws)

    async def push_event(self, entity_id: str, state: str):
        event = {"id": 1, "type": "event",
                 "event": {"event_type": "state_changed",
                           "data": {"entity_id": entity_id,
                                    "new_state": {"entity_id": entity_id, "state": state,
                                                  "attributes": {}}}}}
        for ws in list(self.sockets):
            await ws.send(json.dumps(event))


class Recorder:
    def __init__(self):
        self.states = []
        self.connections = []
        self.connected_event = asyncio.Event()
        self.disconnected_event = asyncio.Event()

    async def on_state(self, st):
        self.states.append(st)

    async def on_conn(self, up):
        self.connections.append(up)
        if up:
            self.connected_event.set()
            self.disconnected_event.clear()
        else:
            self.disconnected_event.set()
            self.connected_event.clear()


@pytest.fixture
async def server():
    srv = FakeHAServer()
    url = await srv.start()
    yield srv, url
    await srv.stop()


async def make_client(url, **kw) -> tuple[RealHAClient, Recorder]:
    client = RealHAClient(url, TOKEN, reconnect_min=0.05, reconnect_max=0.2, **kw)
    rec = Recorder()
    client.on_state_changed(rec.on_state)
    client.on_connection_changed(rec.on_conn)
    return client, rec


async def test_connect_auth_subscribe_and_initial_states(server):
    srv, url = server
    client, rec = await make_client(url)
    await client.start()
    try:
        await asyncio.wait_for(rec.connected_event.wait(), 5)
        # initial full snapshot pushed through the state callback
        await asyncio.wait_for(_until(lambda: rec.states), 5)
        assert rec.states[0].entity_id == "climate.thermostat"
        assert any(m["type"] == "subscribe_events" for m in srv.received)
    finally:
        await client.stop()


async def test_live_events_flow_through(server):
    srv, url = server
    client, rec = await make_client(url)
    await client.start()
    try:
        await asyncio.wait_for(rec.connected_event.wait(), 5)
        rec.states.clear()
        await srv.push_event("light.kitchen", "on")
        await asyncio.wait_for(
            _until(lambda: any(s.entity_id == "light.kitchen" for s in rec.states)), 5)
    finally:
        await client.stop()


async def test_reconnects_after_drop_with_backoff(server):
    srv, url = server
    client, rec = await make_client(url)
    await client.start()
    try:
        await asyncio.wait_for(rec.connected_event.wait(), 5)
        assert srv.connections == 1

        await srv.drop_all()
        await asyncio.wait_for(rec.disconnected_event.wait(), 5)
        await asyncio.wait_for(rec.connected_event.wait(), 5)
        assert srv.connections >= 2
        assert rec.connections[:3] == [True, False, True]

        # service calls work again on the new socket
        await client.call_service("climate", "set_temperature",
                                  {"entity_id": "climate.thermostat", "temperature": 70})
        assert any(m["type"] == "call_service" for m in srv.received)
    finally:
        await client.stop()


async def test_auth_rejection_keeps_retrying_without_crash():
    srv = FakeHAServer(accept_auth=False)
    url = await srv.start()
    client, rec = await make_client(url)
    await client.start()
    try:
        await asyncio.wait_for(_until(lambda: srv.connections >= 2), 5)
        assert client.connected is False
        assert True not in rec.connections
    finally:
        await client.stop()
        await srv.stop()


async def test_call_service_falls_back_to_rest_when_ws_down():
    client = RealHAClient("http://ha.invalid:8123", TOKEN)
    posted = {}

    def handler(request: httpx.Request) -> httpx.Response:
        posted["url"] = str(request.url)
        posted["body"] = json.loads(request.content)
        posted["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=[])

    client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                     base_url="http://ha.invalid:8123",
                                     headers={"Authorization": f"Bearer {TOKEN}"})
    await client.call_service("climate", "set_temperature",
                              {"entity_id": "climate.thermostat", "temperature": 70})
    assert posted["url"].endswith("/api/services/climate/set_temperature")
    assert posted["body"] == {"temperature": 70, "entity_id": "climate.thermostat"}
    assert posted["auth"] == f"Bearer {TOKEN}"
    await client.stop()


async def test_rest_error_raises_haerror():
    client = RealHAClient("http://ha.invalid:8123", TOKEN)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                     base_url="http://ha.invalid:8123")
    with pytest.raises(HAError):
        await client.call_service("script", "turn_on", {"entity_id": "script.x"})
    await client.stop()


async def _until(predicate):
    while not predicate():
        await asyncio.sleep(0.01)
    return True
