import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from starlette.staticfiles import StaticFiles

from .api import auth, routes_debug, routes_overrides, routes_state, routes_system
from .config import Settings
from .db import init_db, make_engine, make_session_factory
from .ha.entities import EntityMap
from .ha.mock import MockHAClient
from .ha.real import RealHAClient
from .services.broker import StateBroker
from .services.honeywell import ClimateCommander
from .services.overrides import OverrideEngine, OverrideService
from .services.snapshots import SnapshotService
from .services.views import build_house_state
from .timeutil import Clock, utcnow

logging.basicConfig(level=logging.INFO)


class SPAStaticFiles(StaticFiles):
    """Serve the built PWA; unknown paths fall back to index.html so
    client-side routes survive a refresh."""

    async def get_response(self, path: str, scope):
        from starlette.exceptions import HTTPException as StarletteHTTPException
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as e:
            if e.status_code == 404 and not path.startswith("api"):
                return await super().get_response("index.html", scope)
            raise


def _default_static_dir() -> Path:
    override = os.environ.get("HESTIA_STATIC_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"


def create_app(settings: Settings | None = None, *, ha_client=None,
               clock: Clock = utcnow, serve_static: bool = True) -> FastAPI:
    settings = settings or Settings()
    em = EntityMap.load()

    if ha_client is not None:
        ha = ha_client
    elif settings.ha_mode == "mock":
        ha = MockHAClient(em, tz=settings.timezone)
    else:
        ha = RealHAClient(settings.ha_url, settings.ha_token,
                          reconnect_min=settings.ha_reconnect_min_seconds,
                          reconnect_max=settings.ha_reconnect_max_seconds)

    db_engine = make_engine(settings.database_url)
    sessions = make_session_factory(db_engine)

    broker = StateBroker(ha, clock)
    commander = ClimateCommander(sessions, ha, settings, broker, clock)
    overrides = OverrideService(sessions, ha, em, settings, clock, broker, commander)
    engine = OverrideEngine(overrides, settings)
    commander.trigger_sweep = engine.sweep
    snapshots = SnapshotService(sessions, broker, settings, clock)

    async def compose() -> dict:
        active = await overrides.active()
        alerts = await overrides.count_revert_alerts()
        house = build_house_state(broker.states, em, active, broker.ha_connected,
                                  broker.as_of, alerts)
        return house.model_dump(mode="json")

    broker.composer = compose

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_db(db_engine)
        await broker.start()
        await ha.start()
        await engine.start()
        await overrides.rehydrate_inflight_commands()
        await snapshots.start()
        yield
        await snapshots.stop()
        await engine.stop()
        await commander.stop()
        await broker.stop()
        await ha.stop()
        await db_engine.dispose()

    app = FastAPI(title="Hestia", lifespan=lifespan)
    app.state.ctx = SimpleNamespace(
        settings=settings, ha=ha, broker=broker, overrides=overrides,
        engine=engine, commander=commander, snapshots=snapshots,
        sessions=sessions, entity_map=em,
    )

    app.include_router(auth.router)
    app.include_router(routes_state.router)
    app.include_router(routes_overrides.router)
    app.include_router(routes_system.router)
    app.include_router(routes_debug.router)

    if serve_static:
        static_dir = _default_static_dir()
        if static_dir.is_dir():
            app.mount("/", SPAStaticFiles(directory=static_dir, html=True), name="spa")

    return app


app = create_app()
