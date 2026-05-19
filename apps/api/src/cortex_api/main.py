"""FastAPI application factory."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from cortex_api.config import Settings, get_settings
from cortex_api.i18n import I18nRegistry
from cortex_api.middleware.network_gate import NetworkGateMiddleware
from cortex_api.middleware.request_id import RequestIdMiddleware
from cortex_api.middleware.request_log import RequestLogMiddleware
from cortex_api.routers import config as config_router
from cortex_api.routers import export, health, products, sessions, verify
from cortex_api.state import AppState
from cortex_observability.logging import configure_logging, get_logger

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    state = AppState(settings)
    app.state.app_state = state
    app.state.i18n = I18nRegistry.load(settings.paths.locales_dir)
    log.info(
        "app.starting",
        bind=f"{settings.app.bind_host}:{settings.app.bind_port}",
        online_default=settings.network.allow_online,
        online_modes=settings.network.allow_online_modes,
        locales=settings.app.supported_locales,
        data_root=str(state.paths.data_root),
        products=len(state.ontology.products),
        aliases=len(state.aliases.clusters),
    )
    yield
    log.info("app.stopping")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(
        level=settings.observability.log_level,
        fmt=settings.observability.log_format,
    )

    app = FastAPI(
        title="Cortex Presales",
        version="0.1.0",
        docs_url="/_docs" if settings.app.expose_docs else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.add_middleware(RequestLogMiddleware)
    app.add_middleware(NetworkGateMiddleware, settings=settings.network)
    app.add_middleware(RequestIdMiddleware)

    if settings.paths.static_dir.exists():
        app.mount("/static",
                  StaticFiles(directory=settings.paths.static_dir),
                  name="static")

    app.include_router(health.router)
    app.include_router(config_router.router)
    app.include_router(products.router)
    app.include_router(sessions.router)
    app.include_router(export.router)
    app.include_router(verify.router)
    return app


app = create_app()
