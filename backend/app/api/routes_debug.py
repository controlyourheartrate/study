"""Mock-mode-only controls for demos and the degradation drill.

These endpoints 404 unless the app is running with HESTIA_HA_MODE=mock, so
they cannot exist against a real house.
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from ..ha.mock import MockHAClient
from .auth import current_user

router = APIRouter(prefix="/api/debug", tags=["debug"])

SUBSYSTEMS = ("sleepme", "honeywell", "caseta", "unifi", "alexa")


def _mock(request: Request) -> MockHAClient:
    ha = request.app.state.ctx.ha
    if not isinstance(ha, MockHAClient):
        raise HTTPException(404, "debug endpoints exist only in mock mode")
    return ha


@router.post("/ha/disconnect")
async def sever(request: Request, _user: str = Depends(current_user)):
    await _mock(request).debug_sever()
    return {"ha_connected": False}


@router.post("/ha/reconnect")
async def restore(request: Request, _user: str = Depends(current_user)):
    await _mock(request).debug_restore()
    return {"ha_connected": True}


@router.post("/subsystem/{key}")
async def set_subsystem(key: str, available: bool, request: Request,
                        _user: str = Depends(current_user)):
    if key not in SUBSYSTEMS:
        raise HTTPException(404, f"unknown subsystem '{key}'")
    await _mock(request).debug_set_subsystem(key, available)
    return {"subsystem": key, "available": available}
