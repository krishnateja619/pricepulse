"""Main FastAPI application entry point for PricePulse."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pricepulse import __version__
from pricepulse.api.routes import alerts, analytics, products, scraper
from pricepulse.config import get_settings
from pricepulse.db import Database
from pricepulse.logging_config import configure_logging
from pricepulse.scheduler import build_scheduler

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parents[3] / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize SQLite schema and optionally launch the background scheduler."""
    settings = get_settings()
    configure_logging(settings.log_level)
    db = Database(settings.db_path)
    db.init_db()

    scheduler = None
    if settings.enable_scheduler:
        scheduler = build_scheduler(settings, db)
        scheduler.start()
        logger.info("Background scheduler started (every %sh).", settings.scrape_interval_hours)

    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)
            logger.info("Background scheduler stopped.")


def create_app() -> FastAPI:
    """Application factory."""
    settings = get_settings()
    app = FastAPI(
        title="PricePulse API",
        description=(
            "E-commerce price & trend tracker powered by Playwright, FastAPI, SQLite, "
            "and automated alert rules."
        ),
        version=__version__,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(products.router)
    app.include_router(alerts.router)
    app.include_router(analytics.router)
    app.include_router(scraper.router)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/api/health", tags=["system"])
    def healthcheck() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/", include_in_schema=False)
    def dashboard() -> FileResponse:
        index_path = STATIC_DIR / "index.html"
        return FileResponse(
            str(index_path),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    return app


app = create_app()
