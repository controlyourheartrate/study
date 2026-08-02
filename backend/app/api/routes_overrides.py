from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..schemas import ClimateHoldRequest, EveningRequest, OverrideInfo, OverrideRecord, SleepTargetRequest
from ..services.overrides import OverrideError
from ..services.views import override_info, override_label
from .auth import current_user

router = APIRouter(prefix="/api/overrides", tags=["overrides"])


def _service(request: Request):
    return request.app.state.ctx.overrides


def _raise(e: OverrideError):
    raise HTTPException(e.status_code, e.message)


@router.post("/climate-hold", response_model=OverrideInfo)
async def climate_hold(body: ClimateHoldRequest, request: Request,
                       user: str = Depends(current_user)):
    try:
        ov = await _service(request).issue_climate_hold(user, body.target_f, body.hours)
    except OverrideError as e:
        _raise(e)
    return override_info(ov)


@router.post("/sleep-target", response_model=OverrideInfo)
async def sleep_target(body: SleepTargetRequest, request: Request,
                       user: str = Depends(current_user)):
    try:
        ov = await _service(request).issue_sleep_target(user, body.side, body.delta_f)
    except OverrideError as e:
        _raise(e)
    return override_info(ov)


@router.post("/evening")
async def evening(body: EveningRequest, request: Request, user: str = Depends(current_user)):
    try:
        ov = await _service(request).issue_evening(user, body.mode)
    except OverrideError as e:
        _raise(e)
    return {"override": override_info(ov) if ov else None, "mode": body.mode}


@router.delete("/{override_id}", response_model=OverrideInfo)
async def cancel(override_id: int, request: Request, user: str = Depends(current_user)):
    try:
        ov = await _service(request).cancel(override_id, user)
    except OverrideError as e:
        _raise(e)
    return override_info(ov)


@router.get("", response_model=list[OverrideRecord])
async def audit_log(request: Request, _user: str = Depends(current_user),
                    limit: int = Query(50, ge=1, le=500)):
    rows = await _service(request).records(limit)
    return [
        OverrideRecord(
            id=ov.id, kind=ov.kind, target=ov.target, label=override_label(ov),
            payload=ov.payload or {}, issued_by=ov.issued_by, issued_at=ov.issued_at,
            expires_at=ov.expires_at, status=ov.status,
            command_status=ov.command_status, command_attempts=ov.command_attempts,
            completed_at=ov.completed_at, last_error=ov.last_error,
            events=[{"at": e.at, "event": e.event, "detail": e.detail or {}} for e in ov.events],
        )
        for ov in rows
    ]
