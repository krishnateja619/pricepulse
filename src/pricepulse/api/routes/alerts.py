"""Alert rule CRUD and triggered alert event endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pricepulse.api.deps import get_db
from pricepulse.db import Database
from pricepulse.models import AlertEventOut, AlertRuleCreate, AlertRuleOut, AlertRuleUpdate

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


@router.get("/rules", response_model=list[AlertRuleOut])
def list_rules(
    active_only: bool = Query(default=False),
    db: Database = Depends(get_db),
) -> list[AlertRuleOut]:
    """List configured alert rules."""
    return [AlertRuleOut(**row) for row in db.list_alert_rules(active_only=active_only)]


@router.post("/rules", response_model=AlertRuleOut, status_code=status.HTTP_201_CREATED)
def create_rule(
    payload: AlertRuleCreate,
    db: Database = Depends(get_db),
) -> AlertRuleOut:
    """Create a global or product-specific price alert rule."""
    if payload.product_id is not None and db.get_product(payload.product_id) is None:
        raise HTTPException(status_code=404, detail="Referenced product_id not found")
    rule = db.create_alert_rule(
        rule_type=payload.rule_type,
        threshold_value=payload.threshold_value,
        product_id=payload.product_id,
        active=payload.active,
    )
    return AlertRuleOut(**rule)


@router.patch("/rules/{rule_id}", response_model=AlertRuleOut)
def update_rule(
    rule_id: int,
    payload: AlertRuleUpdate,
    db: Database = Depends(get_db),
) -> AlertRuleOut:
    """Update an alert rule's threshold or active status."""
    existing = db.get_alert_rule(rule_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Alert rule not found")
    if (
        existing["rule_type"] == "percent_drop"
        and payload.threshold_value is not None
        and payload.threshold_value > 100
    ):
        raise HTTPException(
            status_code=422,
            detail="percent_drop threshold_value must be between 0 and 100",
        )
    updated = db.update_alert_rule(
        rule_id=rule_id,
        threshold_value=payload.threshold_value,
        active=payload.active,
    )
    return AlertRuleOut(**updated)  # type: ignore[arg-type]


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(rule_id: int, db: Database = Depends(get_db)) -> None:
    """Delete an alert rule."""
    if not db.delete_alert_rule(rule_id):
        raise HTTPException(status_code=404, detail="Alert rule not found")


@router.get("/events", response_model=list[AlertEventOut])
def list_events(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    db: Database = Depends(get_db),
) -> list[AlertEventOut]:
    """List triggered price alert events."""
    rows = db.list_alert_events(unread_only=unread_only, limit=limit)
    return [AlertEventOut(**row) for row in rows]


@router.post("/events/{event_id}/read")
def mark_event_read(event_id: int, db: Database = Depends(get_db)) -> dict[str, bool]:
    """Mark a single alert event as read."""
    if not db.mark_alert_read(event_id):
        raise HTTPException(status_code=404, detail="Alert event not found")
    return {"ok": True}


@router.post("/events/read-all")
def mark_all_events_read(db: Database = Depends(get_db)) -> dict[str, int]:
    """Mark all unread alert events as read."""
    count = db.mark_all_alerts_read()
    return {"updated": count}
