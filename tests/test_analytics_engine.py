"""Unit and API tests for 1-year price analytics and Buy vs. Wait recommendations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from pricepulse.analytics_engine import analyze_price_history


def _series(prices: list[float], step_days: int = 10) -> list[dict[str, object]]:
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    total = len(prices)
    return [
        {
            "price": price,
            "scraped_at": (now - timedelta(days=(total - 1 - i) * step_days)).isoformat(),
        }
        for i, price in enumerate(prices)
    ]


def test_buy_now_near_yearly_low() -> None:
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    prices = [60000, 58000, 55000, 54000, 56000, 53000, 52000, 50000, 48000, 44999]
    rec = analyze_price_history(
        current_price=44999.0,
        currency="INR",
        snapshots=_series(prices, step_days=30),
        window_days=365,
        now=now,
    )
    assert rec["verdict"] == "BUY NOW"
    assert rec["should_buy"] is True
    assert rec["score"] >= 70
    assert rec["min_price"] == 44999.0
    assert rec["max_price"] == 60000.0
    assert rec["pct_from_low"] == 0.0
    assert len(rec["reasons"]) >= 2


def test_overpriced_near_yearly_high() -> None:
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    prices = [40000, 41000, 42000, 43000, 44000, 45000, 46000, 48000, 52000, 58000]
    rec = analyze_price_history(
        current_price=58000.0,
        currency="INR",
        snapshots=_series(prices, step_days=25),
        window_days=365,
        now=now,
    )
    assert rec["verdict"] == "OVERPRICED"
    assert rec["should_buy"] is False
    assert rec["score"] < 30
    assert rec["percentile_rank"] == 100.0


def test_tracking_when_single_snapshot() -> None:
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    rec = analyze_price_history(
        current_price=1999.0,
        currency="INR",
        snapshots=[{"price": 1999.0, "scraped_at": now.isoformat()}],
        window_days=365,
        now=now,
    )
    assert rec["verdict"] == "TRACKING"
    assert rec["should_buy"] is None
    assert rec["confidence"] == "low"


def test_import_simulate_and_recommendation_api(client: TestClient) -> None:
    track = client.post(
        "/api/products/track",
        json={
            "url": "https://www.amazon.in/dp/B0TEST1234",
            "manual_title": "Test Laptop",
            "manual_price": 45000.0,
            "manual_currency": "INR",
        },
    )
    assert track.status_code == 201
    pid = track.json()["product"]["id"]

    # Initially only 1 snapshot -> TRACKING
    rec0 = client.get(f"/api/products/{pid}/recommendation?days=365").json()
    assert rec0["verdict"] == "TRACKING"

    # Import real historical CSV rows (higher prices earlier -> current 45000 is a BUY NOW)
    csv_text = (
        "date,price\n2026-02-01,62000\n2026-05-15,59000\n2026-09-01,56000\n2026-11-20,52000\n"
    )
    imp = client.post(f"/api/products/{pid}/history/import", json={"csv_text": csv_text})
    assert imp.status_code == 200
    assert imp.json()["imported_count"] == 4
    assert imp.json()["recommendation"]["verdict"] == "BUY NOW"

    # Simulate 1-year preview history
    sim = client.post(f"/api/products/{pid}/simulate-year?days=365")
    assert sim.status_code == 200
    assert sim.json()["imported_count"] > 100

    detail = client.get(f"/api/products/{pid}?days=365").json()
    assert detail["recommendation"] is not None
    assert len(detail["history"]) > 100
