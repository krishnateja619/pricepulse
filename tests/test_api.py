"""Integration tests for FastAPI endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_healthcheck(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_seed_products_analytics_and_export(client: TestClient) -> None:
    seed_resp = client.post("/api/scrape/seed?days=5")
    assert seed_resp.status_code == 200
    seeded = seed_resp.json()
    assert seeded["products"] > 0
    assert seeded["snapshots"] == seeded["products"] * 5

    # Summary KPIs
    summary = client.get("/api/analytics/summary").json()
    assert summary["total_products"] == seeded["products"]
    assert summary["total_snapshots"] == seeded["snapshots"]
    assert summary["price_drops_count"] > 0

    # Category filtering & search
    categories = client.get("/api/products/categories").json()
    assert "Science" in categories

    filtered = client.get("/api/products?category=Science&sort_by=price&sort_dir=asc").json()
    assert filtered["total"] > 0
    first_id = filtered["items"][0]["id"]

    # Product detail with history
    detail = client.get(f"/api/products/{first_id}").json()
    assert detail["id"] == first_id
    assert len(detail["history"]) == 5

    # Export CSV & JSON
    csv_resp = client.get("/api/products/export?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "current_price" in csv_resp.text

    json_resp = client.get("/api/products/export?format=json")
    assert json_resp.status_code == 200
    assert len(json_resp.json()) == seeded["products"]


def test_alert_rule_crud_and_validation(client: TestClient) -> None:
    invalid = client.post(
        "/api/alerts/rules",
        json={"rule_type": "percent_drop", "threshold_value": 150},
    )
    assert invalid.status_code == 422

    created = client.post(
        "/api/alerts/rules",
        json={"rule_type": "target_price", "threshold_value": 25.0},
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]

    updated = client.patch(
        f"/api/alerts/rules/{rule_id}",
        json={"threshold_value": 20.0, "active": False},
    )
    assert updated.status_code == 200
    assert updated.json()["threshold_value"] == 20.0
    assert updated.json()["active"] is False

    deleted = client.delete(f"/api/alerts/rules/{rule_id}")
    assert deleted.status_code == 204

    missing = client.delete(f"/api/alerts/rules/{rule_id}")
    assert missing.status_code == 404


def test_product_not_found(client: TestClient) -> None:
    resp = client.get("/api/products/999999")
    assert resp.status_code == 404


def test_dashboard_served(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "PricePulse" in resp.text
