"""Unit tests for SQLite persistence, price tracking, and alert evaluation."""

from __future__ import annotations

from pricepulse.alerts import evaluate_price_alerts
from pricepulse.db import Database
from pricepulse.models import ScrapedProduct


def _make_item(price: float, title: str = "Sapiens") -> ScrapedProduct:
    return ScrapedProduct(
        external_id="sapiens_996",
        source="books_toscrape",
        title=title,
        url="https://books.toscrape.com/catalogue/sapiens_996/index.html",
        category="Science",
        price=price,
        currency="GBP",
        availability="In stock",
        in_stock=True,
        rating=5,
    )


def test_upsert_tracks_price_history_and_extrema(temp_db: Database) -> None:
    pid, old1, new1 = temp_db.upsert_product_and_snapshot(
        _make_item(50.00), scraped_at="2026-01-01T00:00:00+00:00"
    )
    assert old1 is None
    assert new1 == 50.00

    pid2, old2, new2 = temp_db.upsert_product_and_snapshot(
        _make_item(40.00), scraped_at="2026-01-02T00:00:00+00:00"
    )
    assert pid2 == pid
    assert old2 == 50.00
    assert new2 == 40.00

    # Re-scraping an unchanged price must not erase the recorded previous price drop.
    _, old3, new3 = temp_db.upsert_product_and_snapshot(
        _make_item(40.00), scraped_at="2026-01-03T00:00:00+00:00"
    )
    assert old3 == 40.00
    assert new3 == 40.00

    product = temp_db.get_product(pid)
    assert product is not None
    assert product["current_price"] == 40.00
    assert product["previous_price"] == 50.00
    assert product["min_price"] == 40.00
    assert product["max_price"] == 50.00
    assert product["change_percent"] == -20.0

    history = temp_db.get_product_history(pid)
    assert len(history) == 3


def test_alert_rules_trigger_on_percent_drop_and_target_price(temp_db: Database) -> None:
    temp_db.create_alert_rule(rule_type="percent_drop", threshold_value=15.0)
    pid, _, _ = temp_db.upsert_product_and_snapshot(_make_item(60.00))
    temp_db.create_alert_rule(rule_type="target_price", threshold_value=45.0, product_id=pid)

    _, old_p, new_p = temp_db.upsert_product_and_snapshot(_make_item(42.00))
    events = evaluate_price_alerts(
        db=temp_db,
        product_id=pid,
        product_title="Sapiens",
        currency="GBP",
        old_price=old_p,
        new_price=new_p,
    )

    assert len(events) == 2
    all_events = temp_db.list_alert_events()
    assert len(all_events) == 2
    assert all(ev["is_read"] is False for ev in all_events)

    assert temp_db.mark_all_alerts_read() == 2
    assert temp_db.list_alert_events(unread_only=True) == []
