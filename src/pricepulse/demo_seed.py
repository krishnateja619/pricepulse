"""Deterministic demo data seeder for instant local exploration and screenshots."""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

from pricepulse.alerts import evaluate_price_alerts
from pricepulse.db import Database
from pricepulse.models import ScrapedProduct

DEMO_CATALOG: list[dict[str, object]] = [
    {
        "external_id": "sapiens-a-brief-history-of-humankind_996",
        "title": "Sapiens: A Brief History of Humankind",
        "category": "Science",
        "base_price": 54.23,
        "rating": 5,
        "in_stock": True,
    },
    {
        "external_id": "a-short-history-of-nearly-everything_102",
        "title": "A Short History of Nearly Everything",
        "category": "Science",
        "base_price": 52.40,
        "rating": 5,
        "in_stock": True,
    },
    {
        "external_id": "the-origin-of-species_499",
        "title": "The Origin of Species",
        "category": "Science",
        "base_price": 38.90,
        "rating": 4,
        "in_stock": True,
    },
    {
        "external_id": "immunity-how-elie-metchnikoff-changed_900",
        "title": "Immunity: How Elie Metchnikoff Changed the Course of Modern Medicine",
        "category": "Science",
        "base_price": 46.50,
        "rating": 4,
        "in_stock": True,
    },
    {
        "external_id": "sharp-objects_997",
        "title": "Sharp Objects",
        "category": "Mystery",
        "base_price": 47.82,
        "rating": 4,
        "in_stock": True,
    },
    {
        "external_id": "in-a-dark-dark-wood_963",
        "title": "In a Dark, Dark Wood",
        "category": "Mystery",
        "base_price": 24.99,
        "rating": 3,
        "in_stock": True,
    },
    {
        "external_id": "the-past-never-ends_942",
        "title": "The Past Never Ends",
        "category": "Mystery",
        "base_price": 56.50,
        "rating": 4,
        "in_stock": False,
    },
    {
        "external_id": "a-murder-in-time_877",
        "title": "A Murder in Time",
        "category": "Mystery",
        "base_price": 19.64,
        "rating": 5,
        "in_stock": True,
    },
    {
        "external_id": "its-only-the-himalayas_981",
        "title": "It's Only the Himalayas",
        "category": "Travel",
        "base_price": 45.17,
        "rating": 2,
        "in_stock": True,
    },
    {
        "external_id": "full-moon-over-noahs-ark_811",
        "title": "Full Moon over Noah's Ark",
        "category": "Travel",
        "base_price": 49.43,
        "rating": 4,
        "in_stock": True,
    },
    {
        "external_id": "see-america-a-celebration_732",
        "title": "See America: A Celebration of Our National Parks",
        "category": "Travel",
        "base_price": 48.87,
        "rating": 3,
        "in_stock": True,
    },
    {
        "external_id": "neither-here-nor-there_198",
        "title": "Neither Here nor There: Travels in Europe",
        "category": "Travel",
        "base_price": 38.95,
        "rating": 4,
        "in_stock": True,
    },
    {
        "external_id": "soumission_998",
        "title": "Soumission",
        "category": "Fiction",
        "base_price": 50.10,
        "rating": 3,
        "in_stock": True,
    },
    {
        "external_id": "private-paris_958",
        "title": "Private Paris (Private #10)",
        "category": "Fiction",
        "base_price": 47.61,
        "rating": 5,
        "in_stock": True,
    },
    {
        "external_id": "we-love-you-charlie-freeman_954",
        "title": "We Love You, Charlie Freeman",
        "category": "Fiction",
        "base_price": 50.27,
        "rating": 5,
        "in_stock": True,
    },
    {
        "external_id": "thirst_946",
        "title": "Thirst",
        "category": "Fiction",
        "base_price": 21.85,
        "rating": 5,
        "in_stock": True,
    },
]


def seed_demo_data(db: Database, days: int = 365, seed: int = 42) -> dict[str, int]:
    """Populate SQLite with realistic 1-year (default) price history and alert rules."""
    db.init_db()
    rng = random.Random(seed)

    # Create a global 10% drop alert rule if no rules exist yet.
    if not db.list_alert_rules():
        db.create_alert_rule(rule_type="percent_drop", threshold_value=10.0, product_id=None)

    now = datetime.now(timezone.utc).replace(microsecond=0)
    snapshots_saved = 0
    alerts_triggered = 0
    run_id = db.create_scrape_run(
        source="demo_seed",
        started_at=(now - timedelta(seconds=12)).isoformat(),
    )

    for idx, entry in enumerate(DEMO_CATALOG):
        ext_id = str(entry["external_id"])
        title = str(entry["title"])
        category = str(entry["category"])
        base_price = float(entry["base_price"])
        rating = int(entry["rating"])
        in_stock = bool(entry["in_stock"])
        url = f"https://books.toscrape.com/catalogue/{ext_id}/index.html"
        availability = "In stock (14 available)" if in_stock else "Out of stock"

        # Build historical points from days-1 down to 2 days ago (exact count for small days).
        step = 3 if days >= 180 else 1
        hist_entries: list[tuple[str, float]] = []
        price = base_price
        for day_offset in range(days - 1, 1, -step):
            ts = (now - timedelta(days=day_offset)).isoformat()
            seasonal = 1.0 + 0.14 * math.sin((day_offset / 365.0) * 2.0 * math.pi + idx * 0.7)
            sale_dip = -0.13 if (day_offset % 75 < 7) else 0.0
            noise = rng.uniform(-0.04, 0.05)
            price = round(max(9.99, base_price * (seasonal + sale_dip + noise)), 2)
            hist_entries.append((ts, price))

        # Today's latest price (with crisp drops on every 3rd product for alerts demo).
        latest_price = (
            round(max(9.99, price * rng.uniform(0.82, 0.88)), 2)
            if idx % 3 == 0
            else round(max(9.99, price * rng.uniform(0.96, 1.03)), 2)
        )

        # Upsert product with yesterday's price first, then bulk-insert middle points,
        # then upsert today's price so alerts & previous_price are accurately computed.
        inr_base = round(base_price * 25.0, 2)
        if not hist_entries:
            price = inr_base
        else:
            hist_entries = [(ts, round(p * 25.0, 2)) for ts, p in hist_entries]
            price = hist_entries[-1][1]
        latest_price = (
            round(max(199.0, price * rng.uniform(0.82, 0.88)), 2)
            if idx % 3 == 0
            else round(max(199.0, price * rng.uniform(0.96, 1.03)), 2)
        )
        product = ScrapedProduct(
            external_id=ext_id,
            source="demo_seed",
            title=title,
            url=url,
            category=category,
            price=price,
            currency="INR",
            availability=availability,
            in_stock=in_stock,
            rating=rating,
            image_url=None,
        )
        # First ensure product exists with yesterday's price.
        product_id, _, _ = db.upsert_product_and_snapshot(
            item=product,
            scraped_at=(now - timedelta(days=1)).isoformat(),
            scrape_run_id=run_id,
        )
        snapshots_saved += 1

        if hist_entries:
            inserted = db.bulk_insert_snapshots(
                product_id=product_id,
                entries=hist_entries,
                currency="INR",
                availability=availability,
                in_stock=in_stock,
                rating=rating,
            )
            snapshots_saved += inserted

        latest_product = ScrapedProduct(
            external_id=ext_id,
            source="demo_seed",
            title=title,
            url=url,
            category=category,
            price=latest_price,
            currency="INR",
            availability=availability,
            in_stock=in_stock,
            rating=rating,
            image_url=None,
        )
        product_id, old_price, new_price = db.upsert_product_and_snapshot(
            item=latest_product,
            scraped_at=now.isoformat(),
            scrape_run_id=run_id,
        )
        snapshots_saved += 1
        events = evaluate_price_alerts(
            db=db,
            product_id=product_id,
            product_title=title,
            currency="INR",
            old_price=old_price,
            new_price=new_price,
            triggered_at=now.isoformat(),
        )
        alerts_triggered += len(events)

    db.finish_scrape_run(
        run_id=run_id,
        status="completed",
        products_found=len(DEMO_CATALOG),
        snapshots_saved=snapshots_saved,
        alerts_triggered=alerts_triggered,
        duration_seconds=0.8,
        finished_at=now.isoformat(),
    )

    return {
        "products": len(DEMO_CATALOG),
        "snapshots": snapshots_saved,
        "alerts": alerts_triggered,
    }
