"""Command-line interface for PricePulse."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
from pathlib import Path

import uvicorn

from pricepulse.alerts import evaluate_price_alerts, send_webhook_notifications
from pricepulse.config import get_settings
from pricepulse.db import Database
from pricepulse.demo_seed import seed_demo_data
from pricepulse.logging_config import configure_logging
from pricepulse.scheduler import build_scheduler
from pricepulse.scraper.runner import run_scrape_job
from pricepulse.scraper.url_tracker import scrape_product_url

logger = logging.getLogger(__name__)


def _export_products(db: Database, fmt: str, output_path: Path) -> int:
    products, _ = db.list_products(limit=10000, offset=0, sort_by="category", sort_dir="asc")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "json":
        output_path.write_text(json.dumps(products, indent=2), encoding="utf-8")
        return len(products)

    fieldnames = [
        "id",
        "external_id",
        "source",
        "title",
        "category",
        "currency",
        "current_price",
        "previous_price",
        "min_price",
        "max_price",
        "change_percent",
        "rating",
        "in_stock",
        "availability",
        "url",
        "last_scraped_at",
    ]
    with output_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(products)
    return len(products)


async def _run_scheduler_forever() -> None:
    settings = get_settings()
    db = Database(settings.db_path)
    db.init_db()
    scheduler = build_scheduler(settings, db)
    scheduler.start()
    logger.info(
        "Scheduler active (interval=%sh). Press Ctrl+C to stop.",
        settings.scrape_interval_hours,
    )
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        scheduler.shutdown(wait=False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pricepulse",
        description="E-commerce price & trend tracker CLI (Playwright + FastAPI + SQLite).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    scrape_cmd = sub.add_parser("scrape", help="Run configured Playwright scrape targets.")
    scrape_cmd.add_argument("--target", type=str, default=None, help="Run a single target by name.")
    scrape_cmd.add_argument(
        "--max-pages", type=int, default=None, help="Override max pages per target."
    )

    seed_cmd = sub.add_parser("seed", help="Seed realistic demo price history into SQLite.")
    seed_cmd.add_argument("--days", type=int, default=365, help="Number of days of history.")

    track_cmd = sub.add_parser(
        "track", help="Track a single product URL (Amazon, Flipkart, Myntra, etc.)."
    )
    track_cmd.add_argument("url", type=str, help="Product page URL to track.")
    track_cmd.add_argument("--category", type=str, default=None, help="Optional category label.")
    track_cmd.add_argument(
        "--target-price", type=float, default=None, help="Create a target-price alert rule."
    )

    export_cmd = sub.add_parser("export", help="Export tracked products to CSV or JSON.")
    export_cmd.add_argument("--format", choices=["csv", "json"], default="csv")
    export_cmd.add_argument("--output", type=Path, default=Path("data/latest_prices.csv"))

    serve_cmd = sub.add_parser("serve", help="Start the FastAPI server and dashboard.")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8000)
    serve_cmd.add_argument("--reload", action="store_true")

    sub.add_parser("schedule", help="Run the standalone periodic scrape scheduler.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level)
    db = Database(settings.db_path)

    if args.command == "scrape":
        result = asyncio.run(
            run_scrape_job(
                settings=settings,
                db=db,
                target_name=args.target,
                max_pages_override=args.max_pages,
            )
        )
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "completed" else 1

    if args.command == "seed":
        summary = seed_demo_data(db=db, days=args.days)
        print(json.dumps(summary, indent=2))
        return 0

    if args.command == "track":

        async def _track() -> int:
            db.init_db()
            scraped = await scrape_product_url(
                url=args.url, settings=settings, category_override=args.category
            )
            pid, old_price, new_price = db.upsert_product_and_snapshot(item=scraped)
            if args.target_price is not None:
                db.create_alert_rule(
                    rule_type="target_price",
                    threshold_value=args.target_price,
                    product_id=pid,
                )
            events = evaluate_price_alerts(
                db=db,
                product_id=pid,
                product_title=scraped.title,
                currency=scraped.currency,
                old_price=old_price,
                new_price=new_price,
            )
            await send_webhook_notifications(settings.alert_webhook_url, events)
            print(
                json.dumps(
                    {
                        "id": pid,
                        "store": scraped.source,
                        "title": scraped.title,
                        "price": scraped.price,
                        "currency": scraped.currency,
                        "alerts_triggered": len(events),
                    },
                    indent=2,
                )
            )
            return 0

        return asyncio.run(_track())

    if args.command == "export":
        db.init_db()
        count = _export_products(db, args.format, args.output)
        print(f"Exported {count} products to {args.output}")
        return 0

    if args.command == "serve":
        uvicorn.run(
            "pricepulse.api.main:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
        return 0

    if args.command == "schedule":
        asyncio.run(_run_scheduler_forever())
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
