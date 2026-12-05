"""Application factory — creates the FastAPI instance.

Registers the main API router and handles the lifespan (MongoDB + SRE watcher init).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.router import api_router
from app.core.db import connect, disconnect
from app.services.monitor_worker import start_background_monitor, stop_background_monitor
from app.watcher import initialize_watcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
for _noisy in ("botocore", "kubernetes", "urllib3", "pymongo", "httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Startup
    await connect()
    initialize_watcher()
    await start_background_monitor()
    logger.info("SENTINEL started")
    yield
    # Shutdown
    await stop_background_monitor()
    await disconnect()
    logger.info("SENTINEL stopped")


def create_app() -> FastAPI:
    application = FastAPI(
        title="SENTINEL",
        description="Live EKS telemetry with deterministic SRE wake-up triggers.",
        version="0.2.0",
        lifespan=_lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(api_router)

    from fastapi.staticfiles import StaticFiles

    client_dist = Path(__file__).resolve().parent.parent / "client" / "dist"
    if client_dist.exists():
        @application.get("/dashboard", include_in_schema=False)
        async def serve_spa_dashboard():
            return FileResponse(client_dist / "index.html")

        application.mount("/", StaticFiles(directory=client_dist, html=True), name="client")
    else:
        from fastapi.responses import JSONResponse

        @application.get("/", include_in_schema=False)
        async def serve_missing_client():
            return JSONResponse({"status": "client_not_built", "hint": "Run `cd client && npm run build`"}, status_code=503)

    return application


app = create_app()


def run() -> None:
    import uvicorn
    uvicorn.run("app.app:app", host="127.0.0.1", port=8000, reload=False, timeout_graceful_shutdown=2)
