"""Automated background scrape scheduler built with APScheduler."""

from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from pricepulse.config import Settings
from pricepulse.db import Database
from pricepulse.scraper.runner import run_scrape_job

logger = logging.getLogger(__name__)


def build_scheduler(settings: Settings, db: Database) -> AsyncIOScheduler:
    """Create an AsyncIOScheduler configured to run periodic scrape jobs."""
    scheduler = AsyncIOScheduler(timezone="UTC")

    async def _scheduled_job() -> None:
        logger.info("Starting scheduled scrape job (interval=%sh)", settings.scrape_interval_hours)
        result = await run_scrape_job(settings=settings, db=db)
        logger.info("Scheduled scrape finished: %s", result)

    scheduler.add_job(
        _scheduled_job,
        trigger=IntervalTrigger(hours=settings.scrape_interval_hours),
        id="pricepulse_periodic_scrape",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    return scheduler
