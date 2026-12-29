"""Price alert evaluation engine and optional webhook notification sender."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from pricepulse.db import Database

logger = logging.getLogger(__name__)


def evaluate_price_alerts(
    db: Database,
    product_id: int,
    product_title: str,
    currency: str,
    old_price: float | None,
    new_price: float,
    triggered_at: str | None = None,
) -> list[dict[str, Any]]:
    """Evaluate active global and product-specific alert rules for a price observation.

    Returns a list of newly recorded alert event dictionaries.
    """
    rules = db.get_applicable_rules(product_id)
    if not rules:
        return []

    drop_percent: float | None = None
    if old_price is not None and old_price > 0 and new_price < old_price:
        drop_percent = round(((old_price - new_price) / old_price) * 100.0, 2)

    triggered: list[dict[str, Any]] = []
    for rule in rules:
        rule_type = rule["rule_type"]
        threshold = float(rule["threshold_value"])
        should_trigger = False
        message = ""

        if rule_type == "target_price" and new_price <= threshold:
            # Fire on first observation at/below target or when crossing down past it.
            if old_price is None or old_price > threshold or new_price < old_price:
                should_trigger = True
                message = (
                    f"{product_title} hit {currency} {new_price:.2f} "
                    f"(target: <= {currency} {threshold:.2f})."
                )
        elif rule_type == "percent_drop" and drop_percent is not None and drop_percent >= threshold:
            should_trigger = True
            message = (
                f"{product_title} dropped {drop_percent:.1f}% "
                f"({currency} {old_price:.2f} -> {currency} {new_price:.2f})."
            )

        if should_trigger:
            event_id = db.record_alert_event(
                rule_id=rule["id"],
                product_id=product_id,
                old_price=old_price,
                new_price=new_price,
                drop_percent=drop_percent,
                message=message,
                triggered_at=triggered_at,
            )
            event = {
                "id": event_id,
                "rule_id": rule["id"],
                "product_id": product_id,
                "product_title": product_title,
                "old_price": old_price,
                "new_price": new_price,
                "drop_percent": drop_percent,
                "message": message,
            }
            triggered.append(event)
            logger.info("Alert triggered: %s", message)

    return triggered


async def send_webhook_notifications(
    webhook_url: str | None,
    events: list[dict[str, Any]],
) -> None:
    """Deliver triggered alert summaries to an optional webhook endpoint."""
    if not webhook_url or not events:
        return

    summary_lines = [f"- {ev['message']}" for ev in events[:10]]
    payload = {
        "text": f"PricePulse Alert ({len(events)} triggered):\n" + "\n".join(summary_lines),
        "alerts": events,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(webhook_url, json=payload)
            resp.raise_for_status()
        logger.info("Dispatched %d alert(s) to webhook.", len(events))
    except Exception as exc:
        logger.warning("Webhook delivery failed: %s", exc)
