"""Orchestrator coordinating Playwright scrapers, SQLite writes, and alerts."""

from __future__ import annotations

import logging
import time
from typing import Any

from pricepulse.alerts import evaluate_price_alerts, send_webhook_notifications
from pricepulse.config import Settings, TargetConfig, load_targets
from pricepulse.db import Database
from pricepulse.scraper.books_toscrape import BooksToScrapeScraper
from pricepulse.scraper.browser import open_browser_context

logger = logging.getLogger(__name__)


def _select_targets(
    settings: Settings,
    target_name: str | None = None,
    max_pages_override: int | None = None,
) -> list[TargetConfig]:
    targets = [t for t in load_targets(settings.targets_path) if t.enabled]
    if target_name:
        targets = [t for t in targets if t.name.lower() == target_name.lower()]
    if max_pages_override is not None:
        targets = [t.model_copy(update={"max_pages": max_pages_override}) for t in targets]
    return targets


async def run_scrape_job(
    settings: Settings,
    db: Database,
    target_name: str | None = None,
    max_pages_override: int | None = None,
) -> dict[str, Any]:
    """Execute enabled scrape targets, persist snapshots, and evaluate alert rules."""
    db.init_db()
    targets = _select_targets(settings, target_name, max_pages_override)
    source_label = target_name or "all_targets"
    run_id = db.create_scrape_run(source=source_label)
    started = time.perf_counter()

    if not targets:
        duration = time.perf_counter() - started
        db.finish_scrape_run(
            run_id=run_id,
            status="failed",
            products_found=0,
            snapshots_saved=0,
            alerts_triggered=0,
            duration_seconds=duration,
            error_message="No enabled targets matched configuration.",
        )
        return {
            "run_id": run_id,
            "status": "failed",
            "products_found": 0,
            "snapshots_saved": 0,
            "alerts_triggered": 0,
            "error_message": "No enabled targets matched configuration.",
        }

    products_found = 0
    snapshots_saved = 0
    all_alerts: list[dict[str, Any]] = []
    errors: list[str] = []

    scraper = BooksToScrapeScraper(settings)

    try:
        async with open_browser_context(settings) as context:
            for target in targets:
                if target.adapter != "books_toscrape":
                    msg = f"Unsupported adapter '{target.adapter}' for target '{target.name}'."
                    logger.warning(msg)
                    errors.append(msg)
                    continue
                try:
                    items = await scraper.scrape_with_context(context, target)
                    products_found += len(items)
                    for item in items:
                        product_id, old_price, new_price = db.upsert_product_and_snapshot(
                            item=item,
                            scrape_run_id=run_id,
                        )
                        snapshots_saved += 1
                        alerts = evaluate_price_alerts(
                            db=db,
                            product_id=product_id,
                            product_title=item.title,
                            currency=item.currency,
                            old_price=old_price,
                            new_price=new_price,
                        )
                        all_alerts.extend(alerts)
                except Exception as exc:
                    err = f"{target.name}: {exc}"
                    logger.exception("Target scrape failed: %s", err)
                    errors.append(err)

        await send_webhook_notifications(settings.alert_webhook_url, all_alerts)

        duration = time.perf_counter() - started
        status = "failed" if (snapshots_saved == 0 and errors) else "completed"
        error_message = "; ".join(errors) if errors else None
        db.finish_scrape_run(
            run_id=run_id,
            status=status,
            products_found=products_found,
            snapshots_saved=snapshots_saved,
            alerts_triggered=len(all_alerts),
            duration_seconds=duration,
            error_message=error_message,
        )
        return {
            "run_id": run_id,
            "status": status,
            "products_found": products_found,
            "snapshots_saved": snapshots_saved,
            "alerts_triggered": len(all_alerts),
            "duration_seconds": round(duration, 2),
            "error_message": error_message,
        }
    except Exception as exc:
        duration = time.perf_counter() - started
        logger.exception("Fatal scrape run error")
        db.finish_scrape_run(
            run_id=run_id,
            status="failed",
            products_found=products_found,
            snapshots_saved=snapshots_saved,
            alerts_triggered=len(all_alerts),
            duration_seconds=duration,
            error_message=str(exc),
        )
        return {
            "run_id": run_id,
            "status": "failed",
            "products_found": products_found,
            "snapshots_saved": snapshots_saved,
            "alerts_triggered": len(all_alerts),
            "duration_seconds": round(duration, 2),
            "error_message": str(exc),
        }
