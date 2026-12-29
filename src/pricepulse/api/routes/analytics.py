"""Pricing analytics and trend endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from pricepulse.api.deps import get_db
from pricepulse.db import Database
from pricepulse.models import AnalyticsSummaryOut, CategoryStatsOut, ProductOut

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/summary", response_model=AnalyticsSummaryOut)
def get_summary(db: Database = Depends(get_db)) -> AnalyticsSummaryOut:
    """Return high-level pricing and scraping KPIs."""
    return AnalyticsSummaryOut(**db.get_analytics_summary())


@router.get("/categories", response_model=list[CategoryStatsOut])
def get_category_stats(db: Database = Depends(get_db)) -> list[CategoryStatsOut]:
    """Return average, minimum, and maximum prices grouped by category."""
    return [CategoryStatsOut(**row) for row in db.get_category_stats()]


@router.get("/price-drops", response_model=list[ProductOut])
def get_price_drops(
    limit: int = Query(default=10, ge=1, le=50),
    db: Database = Depends(get_db),
) -> list[ProductOut]:
    """Return products with the largest recent percentage price drops."""
    return [ProductOut(**row) for row in db.get_top_price_drops(limit=limit)]
