"""Product listing, URL tracking, history, category, and export endpoints."""

from __future__ import annotations

import csv
import io
import json
import math
import random
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from pricepulse.alerts import evaluate_price_alerts, send_webhook_notifications
from pricepulse.analytics_engine import analyze_price_history
from pricepulse.api.deps import get_app_settings, get_db
from pricepulse.config import Settings
from pricepulse.db import Database
from pricepulse.models import (
    HistoryImportRequest,
    HistoryImportResponse,
    PaginatedProductsOut,
    PriceRecommendationOut,
    PriceSnapshotOut,
    ProductDetailOut,
    ProductOut,
    ScrapedProduct,
    TrackUrlRequest,
    TrackUrlResponse,
)
from pricepulse.scraper.url_tracker import (
    BlockedBySiteError,
    ProductExtractionError,
    canonicalize_product_url,
    detect_store,
    extract_store_product_id,
    infer_default_currency,
    scrape_product_url,
)

router = APIRouter(prefix="/api/products", tags=["products"])


@router.get("", response_model=PaginatedProductsOut)
def list_products(
    search: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=60),
    in_stock_only: bool = Query(default=False),
    sort_by: Literal["title", "price", "rating", "category", "updated_at", "drop"] = "updated_at",
    sort_dir: Literal["asc", "desc"] = "desc",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Database = Depends(get_db),
) -> PaginatedProductsOut:
    """Search, filter, sort, and paginate tracked products."""
    items, total = db.list_products(
        search=search,
        category=category,
        in_stock_only=in_stock_only,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
    )
    return PaginatedProductsOut(items=items, total=total, limit=limit, offset=offset)


@router.get("/categories", response_model=list[str])
def list_categories(db: Database = Depends(get_db)) -> list[str]:
    """Return distinct product categories."""
    return db.list_categories()


@router.get("/export")
def export_products(
    format: Literal["csv", "json"] = Query(default="csv"),
    category: str | None = Query(default=None),
    db: Database = Depends(get_db),
) -> StreamingResponse:
    """Download tracked products as CSV or JSON."""
    products, _ = db.list_products(
        category=category,
        sort_by="category",
        sort_dir="asc",
        limit=5000,
        offset=0,
    )
    if format == "json":
        payload = json.dumps(products, indent=2)
        return StreamingResponse(
            iter([payload]),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="pricepulse_products.json"'},
        )

    buf = io.StringIO()
    fieldnames = [
        "id",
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
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(products)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="pricepulse_products.csv"'},
    )


@router.post("/track", response_model=TrackUrlResponse, status_code=status.HTTP_201_CREATED)
async def track_product_url(
    payload: TrackUrlRequest,
    settings: Settings = Depends(get_app_settings),
    db: Database = Depends(get_db),
) -> TrackUrlResponse:
    """Track a product from Amazon, Flipkart, Myntra, or any supported store URL."""
    try:
        canonical_url = canonicalize_product_url(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    store = detect_store(canonical_url)
    mode: Literal["live_scrape", "manual"] = "live_scrape"

    if payload.manual_price is not None:
        currency = (payload.manual_currency or infer_default_currency(canonical_url, store)).upper()
        title = (payload.manual_title or "").strip() or f"{store.title()} Product"
        category = (payload.category or "").strip() or (
            store.title() if store != "generic" else "Tracked Link"
        )
        scraped = ScrapedProduct(
            external_id=extract_store_product_id(canonical_url, store),
            source=store,
            title=title,
            url=canonical_url,
            category=category,
            price=round(payload.manual_price, 2),
            currency=currency,
            availability="Manual entry",
            in_stock=True,
            rating=None,
            image_url=None,
        )
        mode = "manual"
    else:
        try:
            scraped = await scrape_product_url(
                url=canonical_url,
                settings=settings,
                category_override=payload.category,
            )
        except BlockedBySiteError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ProductExtractionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Failed to fetch {canonical_url}: {exc}",
            ) from exc

    product_id, old_price, new_price = db.upsert_product_and_snapshot(item=scraped)

    alert_rule_id: int | None = None
    if payload.target_price is not None:
        rule = db.create_alert_rule(
            rule_type="target_price",
            threshold_value=payload.target_price,
            product_id=product_id,
        )
        alert_rule_id = int(rule["id"])

    events = evaluate_price_alerts(
        db=db,
        product_id=product_id,
        product_title=scraped.title,
        currency=scraped.currency,
        old_price=old_price,
        new_price=new_price,
    )
    if events:
        await send_webhook_notifications(settings.alert_webhook_url, events)

    product = db.get_product(product_id)
    assert product is not None
    return TrackUrlResponse(
        product=ProductOut(**product),
        alert_rule_id=alert_rule_id,
        alerts_triggered=len(events),
        mode=mode,
        message=(
            f"Tracking {scraped.title} from {store.title()} at "
            f"{scraped.currency} {scraped.price:.2f}."
        ),
    )


@router.post("/{product_id}/refresh", response_model=TrackUrlResponse)
async def refresh_product_price(
    product_id: int,
    settings: Settings = Depends(get_app_settings),
    db: Database = Depends(get_db),
) -> TrackUrlResponse:
    """Re-scrape the live price for a single tracked product URL."""
    existing = db.get_product(product_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Product not found")

    try:
        scraped = await scrape_product_url(
            url=existing["url"],
            settings=settings,
            category_override=existing["category"],
        )
    except BlockedBySiteError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ProductExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to refresh {existing['url']}: {exc}",
        ) from exc

    pid, old_price, new_price = db.upsert_product_and_snapshot(item=scraped)
    events = evaluate_price_alerts(
        db=db,
        product_id=pid,
        product_title=scraped.title,
        currency=scraped.currency,
        old_price=old_price,
        new_price=new_price,
    )
    if events:
        await send_webhook_notifications(settings.alert_webhook_url, events)

    updated = db.get_product(pid)
    assert updated is not None
    return TrackUrlResponse(
        product=ProductOut(**updated),
        alerts_triggered=len(events),
        mode="live_scrape",
        message=f"Updated {scraped.title}: {scraped.currency} {scraped.price:.2f}.",
    )


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(product_id: int, db: Database = Depends(get_db)) -> None:
    """Remove a tracked product and its price history."""
    if not db.delete_product(product_id):
        raise HTTPException(status_code=404, detail="Product not found")


@router.get("/{product_id}/recommendation", response_model=PriceRecommendationOut)
def get_product_recommendation(
    product_id: int,
    days: int = Query(default=365, ge=7, le=730),
    db: Database = Depends(get_db),
) -> PriceRecommendationOut:
    """Analyze up to 1 year of price history and suggest Buy Now vs. Wait."""
    product = db.get_product(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    history = db.get_product_history(product_id, limit=1000)
    rec = analyze_price_history(
        current_price=product["current_price"],
        currency=product["currency"],
        snapshots=history,
        window_days=days,
    )
    return PriceRecommendationOut(**rec)


@router.post("/{product_id}/history/import", response_model=HistoryImportResponse)
def import_product_history(
    product_id: int,
    payload: HistoryImportRequest,
    db: Database = Depends(get_db),
) -> HistoryImportResponse:
    """Import historical (date, price) observations from CSV text."""
    product = db.get_product(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    reader = csv.reader(io.StringIO(payload.csv_text.strip()))
    entries: list[tuple[str, float]] = []
    for row in reader:
        if len(row) < 2:
            continue
        raw_date, raw_price = row[0].strip(), row[1].strip()
        if not raw_date or not raw_price:
            continue
        if raw_date.lower() in ("date", "timestamp", "scraped_at"):
            continue
        try:
            dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            price = float(
                raw_price.replace(",", "").replace("₹", "").replace("$", "").replace("£", "")
            )
            if price > 0:
                entries.append((dt.replace(microsecond=0).isoformat(), round(price, 2)))
        except ValueError:
            continue

    if not entries:
        raise HTTPException(
            status_code=422,
            detail="No valid date,price rows found. Example: 2026-01-15,1499",
        )

    inserted = db.bulk_insert_snapshots(
        product_id=product_id,
        entries=entries,
        currency=product["currency"],
        availability="Imported history",
        in_stock=product["in_stock"],
        rating=product["rating"],
    )
    refreshed_prod = db.get_product(product_id)
    assert refreshed_prod is not None
    history = db.get_product_history(product_id, limit=1000)
    rec = analyze_price_history(
        current_price=refreshed_prod["current_price"],
        currency=refreshed_prod["currency"],
        snapshots=history,
        window_days=365,
    )
    return HistoryImportResponse(
        product_id=product_id,
        imported_count=inserted,
        recommendation=PriceRecommendationOut(**rec),
    )


@router.post("/{product_id}/simulate-year", response_model=HistoryImportResponse)
def simulate_year_history(
    product_id: int,
    days: int = Query(default=365, ge=30, le=365),
    db: Database = Depends(get_db),
) -> HistoryImportResponse:
    """Generate clearly labeled simulated 1-year sample history for demo/preview."""
    product = db.get_product(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    rng = random.Random(product_id * 1009 + days)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    anchor = float(product["current_price"])
    entries: list[tuple[str, float]] = []

    # Create weekly/3-day points across the year (~122 points for 365 days) with seasonal dips.
    step = 3 if days >= 180 else 1
    for days_ago in range(days, 0, -step):
        dt = now - timedelta(days=days_ago)
        seasonal = 1.0 + 0.14 * math.sin(
            (days_ago / 365.0) * 2.0 * math.pi + rng.uniform(-0.1, 0.1)
        )
        noise = rng.uniform(-0.05, 0.06)
        sale_dip = -0.14 if (days_ago % 75 < 6) else 0.0
        price = max(1.0, round(anchor * (seasonal + noise + sale_dip), 2))
        entries.append((dt.isoformat(), price))

    inserted = db.bulk_insert_snapshots(
        product_id=product_id,
        entries=entries,
        currency=product["currency"],
        availability="Simulated 1Y demo",
        in_stock=product["in_stock"],
        rating=product["rating"],
    )
    refreshed_prod = db.get_product(product_id)
    assert refreshed_prod is not None
    history = db.get_product_history(product_id, limit=1000)
    rec = analyze_price_history(
        current_price=refreshed_prod["current_price"],
        currency=refreshed_prod["currency"],
        snapshots=history,
        window_days=365,
    )
    return HistoryImportResponse(
        product_id=product_id,
        imported_count=inserted,
        recommendation=PriceRecommendationOut(**rec),
    )


@router.get("/{product_id}", response_model=ProductDetailOut)
def get_product_detail(
    product_id: int,
    days: int = Query(default=365, ge=7, le=730),
    history_limit: int = Query(default=1000, ge=1, le=2000),
    db: Database = Depends(get_db),
) -> ProductDetailOut:
    """Return a single product along with its historical price series and buy advice."""
    product = db.get_product(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    history = db.get_product_history(product_id, limit=history_limit)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    filtered_history = []
    for snap in history:
        try:
            dt = datetime.fromisoformat(str(snap["scraped_at"]).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt >= cutoff:
                filtered_history.append(snap)
        except ValueError:
            filtered_history.append(snap)
    filtered_history.sort(key=lambda s: str(s["scraped_at"]))

    rec = analyze_price_history(
        current_price=product["current_price"],
        currency=product["currency"],
        snapshots=history,
        window_days=days,
    )
    return ProductDetailOut(
        **product,
        history=filtered_history,
        recommendation=PriceRecommendationOut(**rec),
    )


@router.get("/{product_id}/history", response_model=list[PriceSnapshotOut])
def get_product_history(
    product_id: int,
    limit: int = Query(default=120, ge=1, le=500),
    db: Database = Depends(get_db),
) -> list[PriceSnapshotOut]:
    """Return historical price snapshots for a product."""
    if db.get_product(product_id) is None:
        raise HTTPException(status_code=404, detail="Product not found")
    rows = db.get_product_history(product_id, limit=limit)
    return [PriceSnapshotOut(**row) for row in rows]
