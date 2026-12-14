from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.app.config import BUNDLE_ROOT, STORAGE_DIR, settings
from backend.app.database import init_db
from backend.app.notifications.ws_manager import ws_manager
from backend.app.routers import (
    accounts_router,
    inquiries_router,
    intelligence_router,
    listings_router,
    products_router,
    scheduler_router,
    ws_router,
)
from backend.app.scheduler.cron_manager import cron_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    settings.ensure_directories()
    init_db()
    ws_manager.bind_event_loop(asyncio.get_running_loop())
    cron_manager.start()
    ws_manager.emit(
        "SUCCESS",
        "SYSTEM",
        f"{settings.APP_NAME} initialized (LLM Stack: {settings.PRIMARY_LLM_PROVIDER} -> {settings.FALLBACK_LLM_PROVIDER}).",
    )
    try:
        yield
    finally:
        cron_manager.shutdown()


app = FastAPI(
    title=settings.APP_NAME,
    version="2.0.0",
    description=(
        "Autonomous Facebook Marketplace Listing, Multi-City Scheduling, "
        "Competitor Pricing & Messenger Auto-Responder AI Agent (OpenRouter + Multi-LLM)."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount storage directory so processed & raw product images render inside Approval Mode preview
app.mount("/storage", StaticFiles(directory=str(STORAGE_DIR)), name="storage")

# Register all modular REST & WebSocket routers
app.include_router(accounts_router.router)
app.include_router(products_router.router)
app.include_router(listings_router.router)
app.include_router(intelligence_router.router)
app.include_router(inquiries_router.router)
app.include_router(scheduler_router.router)
app.include_router(ws_router.router)


@app.get("/api/health")
def health_probe() -> dict[str, str]:
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "version": "2.0.0",
        "primary_llm": settings.PRIMARY_LLM_PROVIDER,
        "fallback_llm": settings.FALLBACK_LLM_PROVIDER,
        "timezone": settings.TIMEZONE,
    }


# Serve Frontend Dark-Mode UI & PWA assets cleanly in both dev and PyInstaller .exe builds
FRONTEND_DIR = BUNDLE_ROOT / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
else:
    @app.get("/")
    def root_api_banner() -> JSONResponse:
        return JSONResponse(
            {
                "service": settings.APP_NAME,
                "docs_url": "/docs",
                "websocket_logs": "/ws/logs",
                "status": "Backend operational.",
            }
        )
