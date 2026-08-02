from fastapi import APIRouter, Depends, Query, Request

from .auth import current_user

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/snapshots")
async def snapshots(request: Request, _user: str = Depends(current_user),
                    days: int = Query(14, ge=1, le=90)):
    rows = await request.app.state.ctx.snapshots.list(days)
    return [{"day": s.day.isoformat(), "taken_at": s.taken_at, "payload": s.payload}
            for s in rows]
