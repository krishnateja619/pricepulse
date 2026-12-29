"""Scrape execution, target discovery, and demo seeding endpoints."""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, BackgroundTasks, Depends, Query

from pricepulse.alerts import evaluate_price_alerts, send_webhook_notifications
from pricepulse.api.deps import get_app_settings, get_db
from pricepulse.config import Settings, TargetConfig, load_targets
from pricepulse.db import Database
from pricepulse.demo_seed import seed_demo_data
from pricepulse.models import RefreshLinksResponse, ScrapeRunOut, ScrapeTriggerRequest
from pricepulse.scraper.runner import run_scrape_job
from pricepulse.scraper.url_tracker import BlockedBySiteError, scrape_product_url

router = APIRouter(prefix="/api/scrape", tags=["scraper"])


def _execute_scrape_sync(
    settings: Settings,
    db: Database,
    target_name: str | None,
    max_pages: int | None,
) -> None:
    asyncio.run(
        run_scrape_job(
            settings=settings,
            db=db,
            target_name=target_name,
            max_pages_override=max_pages,
        )
    )


@router.get("/targets", response_model=list[TargetConfig])
def list_targets(settings: Settings = Depends(get_app_settings)) -> list[TargetConfig]:
    """Return configured scraping targets from targets.yaml."""
    return load_targets(settings.targets_path)


@router.get("/runs", response_model=list[ScrapeRunOut])
def list_runs(
    limit: int = Query(default=20, ge=1, le=100),
    db: Database = Depends(get_db),
) -> list[ScrapeRunOut]:
    """Return recent scrape run logs and metrics."""
    return [ScrapeRunOut(**row) for row in db.list_scrape_runs(limit=limit)]


@router.post("/run", status_code=202)
def trigger_scrape(
    payload: ScrapeTriggerRequest,
    background_tasks: BackgroundTasks,
    settings: Settings = Depends(get_app_settings),
    db: Database = Depends(get_db),
) -> dict[str, str]:
    """Queue a Playwright scrape job in the background."""
    background_tasks.add_task(
        _execute_scrape_sync,
        settings,
        db,
        payload.target_name,
        payload.max_pages,
    )
    return {
        "status": "accepted",
        "message": "Scrape job queued. Poll GET /api/scrape/runs for progress.",
    }


@router.post("/seed")
def seed_demo(
    days: int = Query(default=365, ge=2, le=365),
    db: Database = Depends(get_db),
) -> dict[str, int]:
    """Seed realistic 1-year (default) demo price history into SQLite."""
    return seed_demo_data(db=db, days=days)


@router.post("/refresh-links", response_model=RefreshLinksResponse)
async def refresh_tracked_links(
    settings: Settings = Depends(get_app_settings),
    db: Database = Depends(get_db),
) -> RefreshLinksResponse:
    """Refresh prices for all user-added product URLs (Amazon, Flipkart, Myntra, etc.)."""
    links = db.list_tracked_link_products()
    if not links:
        return RefreshLinksResponse(checked=0, updated=0, blocked=0, failed=0, alerts_triggered=0)

    run_id = db.create_scrape_run(source="tracked_links")
    started = time.perf_counter()
    updated = 0
    blocked = 0
    failed = 0
    all_alerts = []
    details: list[dict[str, str | int | float | None]] = []

    for prod in links:
        try:
            scraped = await scrape_product_url(
                url=prod["url"],
                settings=settings,
                category_override=prod["category"],
            )
            pid, old_price, new_price = db.upsert_product_and_snapshot(
                item=scraped,
                scrape_run_id=run_id,
            )
            events = evaluate_price_alerts(
                db=db,
                product_id=pid,
                product_title=scraped.title,
                currency=scraped.currency,
                old_price=old_price,
                new_price=new_price,
            )
            all_alerts.extend(events)
            updated += 1
            details.append(
                {
                    "id": pid,
                    "title": scraped.title,
                    "source": scraped.source,
                    "status": "updated",
                    "price": scraped.price,
                }
            )
        except BlockedBySiteError as exc:
            blocked += 1
            details.append(
                {
                    "id": prod["id"],
                    "title": prod["title"],
                    "source": prod["source"],
                    "status": "blocked",
                    "error": str(exc),
                }
            )
        except Exception as exc:
            failed += 1
            details.append(
                {
                    "id": prod["id"],
                    "title": prod["title"],
                    "source": prod["source"],
                    "status": "failed",
                    "error": str(exc),
                }
            )
        if settings.request_delay_seconds > 0:
            await asyncio.sleep(settings.request_delay_seconds)

    await send_webhook_notifications(settings.alert_webhook_url, all_alerts)
    duration = time.perf_counter() - started
    db.finish_scrape_run(
        run_id=run_id,
        status="completed" if (updated > 0 or (blocked == 0 and failed == 0)) else "failed",
        products_found=len(links),
        snapshots_saved=updated,
        alerts_triggered=len(all_alerts),
        duration_seconds=duration,
        error_message=f"{blocked} blocked, {failed} failed" if (blocked or failed) else None,
    )
    return RefreshLinksResponse(
        checked=len(links),
        updated=updated,
        blocked=blocked,
        failed=failed,
        alerts_triggered=len(all_alerts),
        details=details,
    )
