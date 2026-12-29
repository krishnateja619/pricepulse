"""Pydantic v2 API and domain models."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, model_validator


@dataclass(slots=True)
class ScrapedProduct:
    """Normalized product record returned by any scraper adapter."""

    external_id: str
    source: str
    title: str
    url: str
    category: str
    price: float
    currency: str = "GBP"
    availability: str = "In stock"
    in_stock: bool = True
    rating: int | None = None
    image_url: str | None = None


class ProductOut(BaseModel):
    """Product summary returned by the API."""

    id: int
    external_id: str
    source: str
    title: str
    url: str
    category: str
    currency: str
    image_url: str | None = None
    rating: int | None = None
    availability: str
    in_stock: bool
    current_price: float
    previous_price: float | None = None
    min_price: float
    max_price: float
    change_amount: float | None = None
    change_percent: float | None = None
    last_scraped_at: str
    created_at: str
    updated_at: str


class PriceSnapshotOut(BaseModel):
    """Single historical price observation."""

    id: int
    product_id: int
    price: float
    currency: str
    in_stock: bool
    availability: str
    rating: int | None = None
    scraped_at: str
    scrape_run_id: int | None = None


class PriceRecommendationOut(BaseModel):
    """1-year statistical summary and Buy vs. Wait recommendation."""

    window_days: int
    snapshot_count: int
    days_tracked: int
    current_price: float
    currency: str
    min_price: float
    max_price: float
    avg_price: float
    median_price: float
    volatility_pct: float
    percentile_rank: float
    pct_from_low: float
    pct_from_high: float
    pct_vs_avg: float
    trend_30d: Literal["dropping", "rising", "stable"]
    trend_change_pct: float
    score: int = Field(ge=0, le=100)
    verdict: Literal["BUY NOW", "GOOD DEAL", "WAIT", "OVERPRICED", "FAIR PRICE", "TRACKING"]
    should_buy: bool | None = None
    confidence: Literal["high", "medium", "low"]
    summary: str
    reasons: list[str] = Field(default_factory=list)


class ProductDetailOut(ProductOut):
    """Product record bundled with its price history and buy recommendation."""

    history: list[PriceSnapshotOut] = Field(default_factory=list)
    recommendation: PriceRecommendationOut | None = None


class HistoryImportRequest(BaseModel):
    """Bulk import historical (date, price) observations as CSV text."""

    csv_text: str = Field(min_length=4, max_length=200000)


class HistoryImportResponse(BaseModel):
    """Result of importing or simulating historical price observations."""

    product_id: int
    imported_count: int
    recommendation: PriceRecommendationOut


class AlertRuleCreate(BaseModel):
    """Payload to create a price-drop or target-price alert rule."""

    product_id: int | None = None
    rule_type: Literal["target_price", "percent_drop"]
    threshold_value: float = Field(gt=0)
    active: bool = True

    @model_validator(mode="after")
    def validate_threshold(self) -> AlertRuleCreate:
        if self.rule_type == "percent_drop" and self.threshold_value > 100:
            raise ValueError("percent_drop threshold_value must be between 0 and 100")
        return self


class AlertRuleUpdate(BaseModel):
    """Partial update payload for an existing alert rule."""

    threshold_value: float | None = Field(default=None, gt=0)
    active: bool | None = None


class AlertRuleOut(BaseModel):
    """Alert rule returned by the API."""

    id: int
    product_id: int | None = None
    product_title: str | None = None
    rule_type: Literal["target_price", "percent_drop"]
    threshold_value: float
    active: bool
    created_at: str


class AlertEventOut(BaseModel):
    """Triggered alert event record."""

    id: int
    rule_id: int | None = None
    product_id: int
    product_title: str
    category: str
    currency: str
    old_price: float | None = None
    new_price: float
    drop_percent: float | None = None
    message: str
    is_read: bool
    triggered_at: str


class ScrapeRunOut(BaseModel):
    """Metadata and outcome of a single scrape run."""

    id: int
    source: str
    status: Literal["running", "completed", "failed"]
    products_found: int
    snapshots_saved: int
    alerts_triggered: int
    error_message: str | None = None
    started_at: str
    finished_at: str | None = None
    duration_seconds: float | None = None


class ScrapeTriggerRequest(BaseModel):
    """Optional parameters when triggering a scrape from the API."""

    target_name: str | None = None
    max_pages: int | None = Field(default=None, ge=1, le=20)


class CategoryStatsOut(BaseModel):
    """Aggregated pricing statistics for a single category."""

    category: str
    product_count: int
    in_stock_count: int
    avg_price: float
    min_price: float
    max_price: float
    avg_rating: float | None = None


class AnalyticsSummaryOut(BaseModel):
    """Top-level KPI summary for the dashboard."""

    total_products: int
    in_stock_products: int
    total_snapshots: int
    price_drops_count: int
    unread_alerts: int
    active_rules: int
    avg_price: float
    last_scrape_at: str | None = None
    last_scrape_status: str | None = None


class PaginatedProductsOut(BaseModel):
    """Paginated product list response."""

    items: list[ProductOut]
    total: int
    limit: int
    offset: int


class TrackUrlRequest(BaseModel):
    """Payload to start tracking a product URL (Amazon, Flipkart, Myntra, etc.)."""

    url: str = Field(min_length=8, max_length=2000)
    category: str | None = Field(default=None, max_length=80)
    target_price: float | None = Field(default=None, gt=0)
    manual_title: str | None = Field(default=None, max_length=220)
    manual_price: float | None = Field(default=None, gt=0)
    manual_currency: str | None = Field(default=None, min_length=3, max_length=3)


class TrackUrlResponse(BaseModel):
    """Result of tracking or refreshing a single product URL."""

    product: ProductOut
    alert_rule_id: int | None = None
    alerts_triggered: int = 0
    mode: Literal["live_scrape", "manual"] = "live_scrape"
    message: str


class RefreshLinksResponse(BaseModel):
    """Summary of refreshing all user-tracked product URLs."""

    checked: int
    updated: int
    blocked: int
    failed: int
    alerts_triggered: int
    details: list[dict[str, str | int | float | None]] = Field(default_factory=list)
