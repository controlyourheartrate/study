import asyncio
import contextlib

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect

from .auth import current_user, ws_user

router = APIRouter(prefix="/api", tags=["state"])


@router.get("/health")
def health(request: Request):
    ctx = request.app.state.ctx
    return {"status": "ok", "ha_mode": ctx.settings.ha_mode,
            "ha_connected": ctx.broker.ha_connected}


@router.get("/state")
async def get_state(request: Request, _user: str = Depends(current_user)):
    return await request.app.state.ctx.broker.compose()


@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    ctx = websocket.app.state.ctx
    if ws_user(websocket) is None:
        # Accept first: closing pre-accept becomes an HTTP 403 handshake
        # rejection and the browser would only ever see code 1006.
        await websocket.accept()
        await websocket.close(code=4401)
        return
    await websocket.accept()
    broker = ctx.broker
    q = broker.subscribe()
    try:
        await websocket.send_json({"type": "hello", "house": await broker.compose()})

        async def sender():
            while True:
                payload = await q.get()
                await websocket.send_json(payload)

        async def receiver():
            # We never act on client messages; this only notices disconnects.
            while True:
                await websocket.receive_text()

        send_task = asyncio.create_task(sender())
        recv_task = asyncio.create_task(receiver())
        done, pending = await asyncio.wait({send_task, recv_task},
                                           return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        for task in done:
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                task.result()
    except WebSocketDisconnect:
        pass
    finally:
        broker.unsubscribe(q)
