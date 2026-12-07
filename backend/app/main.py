"""Composition root: wires adapters, engine and transport together."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.adapters.controller_sim import SimBehavior, SimulatedController
from app.adapters.repository import Repository
from app.api.errors import install_error_handlers
from app.api.routes import router
from app.engine.service import InterlockService

# backend/.env (local development). Real environment variables - e.g. set in the
# Render dashboard - always take precedence over the file.
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("interlock")


LOCAL_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173"]


def _cors_origins() -> list[str]:
    """CORS_ORIGINS is a comma-separated list. Render's `fromService.host` gives a bare
    hostname, so origins without a scheme are treated as https://<host>."""
    origins = list(LOCAL_ORIGINS)
    for raw in os.getenv("CORS_ORIGINS", "").split(","):
        o = raw.strip().rstrip("/")
        if not o:
            continue
        if "://" not in o:
            # Render's fromService `host` is the bare service name -> <name>.onrender.com
            o = f"https://{o}" if "." in o else f"https://{o}.onrender.com"
        origins.append(o)
    return origins


def create_app(
    database_url: str | None = None,
    seed_default_junction: bool | None = None,
    tick_interval: float | None = None,
    sim_latency_ms: int | None = None,
) -> FastAPI:
    url = database_url or os.getenv("DATABASE_URL", "sqlite:///./data/interlock.db")
    seed = seed_default_junction if seed_default_junction is not None else os.getenv("SEED_DEFAULT_JUNCTION", "1") == "1"
    tick = tick_interval if tick_interval is not None else float(os.getenv("TICK_INTERVAL_S", "0.25"))
    latency = sim_latency_ms if sim_latency_ms is not None else int(os.getenv("SIM_LATENCY_MS", "150"))

    service = InterlockService(
        Repository(url),
        SimulatedController(SimBehavior(latency_ms=latency)),
        tick_interval=tick,
        seed_default_junction=seed,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await service.start()
        try:
            yield
        finally:
            await service.stop()

    app = FastAPI(
        title="Factory Traffic & Bay Interlock API",
        version="1.0.0",
        description="Event-driven interlock controller. Clients submit intents; the engine owns signal states.",
        lifespan=lifespan,
    )
    app.state.service = service
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)
    app.include_router(router)

    # Production: serve the built React console from the same origin (no CORS,
    # SSE works through one host). Mounted last so /api and /docs win.
    dist = os.getenv("FRONTEND_DIST")
    if dist and Path(dist, "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="console")
        log.info("serving operator console from %s", dist)
    return app


app = create_app()
