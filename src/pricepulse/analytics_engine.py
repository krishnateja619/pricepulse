"""1-year price history analytics and explainable Buy vs. Wait recommendation engine."""

from __future__ import annotations

import math
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any


def _parse_iso(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def analyze_price_history(
    current_price: float,
    currency: str,
    snapshots: list[dict[str, Any]],
    window_days: int = 365,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Analyze historical price snapshots and produce a Buy/Wait recommendation.

    Returns detailed statistics for the requested window (default: 365 days),
    a 0-100 score, verdict (BUY NOW / GOOD DEAL / WAIT / OVERPRICED / TRACKING),
    confidence level, and plain-English reasons.
    """
    ref_now = now or datetime.now(timezone.utc)
    cutoff = ref_now - timedelta(days=window_days)

    filtered: list[tuple[datetime, float]] = []
    for snap in snapshots:
        try:
            dt = _parse_iso(str(snap["scraped_at"]))
            price = float(snap["price"])
        except (KeyError, ValueError, TypeError):
            continue
        if dt >= cutoff and price > 0:
            filtered.append((dt, price))

    filtered.sort(key=lambda pair: pair[0])

    # Include current_price if there are no in-window snapshots yet.
    prices = [p for _, p in filtered] or [round(float(current_price), 2)]
    count = len(filtered)
    days_tracked = (
        max(1, (filtered[-1][0] - filtered[0][0]).days + 1)
        if len(filtered) >= 2
        else (1 if filtered else 0)
    )

    min_p = round(min(prices), 2)
    max_p = round(max(prices), 2)
    avg_p = round(statistics.mean(prices), 2)
    median_p = round(statistics.median(prices), 2)
    std_p = statistics.pstdev(prices) if len(prices) >= 2 else 0.0
    volatility_pct = round((std_p / avg_p) * 100.0, 2) if avg_p > 0 else 0.0

    cur = round(float(current_price), 2)
    pct_from_low = round(((cur - min_p) / min_p) * 100.0, 2) if min_p > 0 else 0.0
    pct_from_high = round(((cur - max_p) / max_p) * 100.0, 2) if max_p > 0 else 0.0
    pct_vs_avg = round(((cur - avg_p) / avg_p) * 100.0, 2) if avg_p > 0 else 0.0

    if max_p > min_p:
        # 0 = at 1Y low (best price), 100 = at 1Y high (worst price).
        percentile_rank = round(((cur - min_p) / (max_p - min_p)) * 100.0, 1)
        percentile_rank = max(0.0, min(100.0, percentile_rank))
    else:
        percentile_rank = 50.0

    # Confidence based on number of observations & calendar span.
    if count >= 30 and days_tracked >= 60:
        confidence = "high"
    elif count >= 7 or days_tracked >= 14:
        confidence = "medium"
    else:
        confidence = "low"

    # 30-day short-term trend.
    cutoff_30 = ref_now - timedelta(days=30)
    recent_prices = [p for dt, p in filtered if dt >= cutoff_30]
    trend_30d = "stable"
    trend_change_pct = 0.0
    if len(recent_prices) >= 2:
        # Compare current price against the earlier half of the 30-day window.
        split = max(1, len(recent_prices) // 2)
        baseline = statistics.mean(recent_prices[:split])
        if baseline > 0:
            trend_change_pct = round(((cur - baseline) / baseline) * 100.0, 2)
            if trend_change_pct <= -3.0:
                trend_30d = "dropping"
            elif trend_change_pct >= 3.0:
                trend_30d = "rising"

    # Detect not enough history yet (including multiple scrapes from the same single day).
    unique_days = {dt.date() for dt, _ in filtered}
    if count < 2 or len(unique_days) < 2:
        obs_msg = (
            "Only 1 price observation is recorded so far."
            if count <= 1
            else f"All {count} snapshots are from the same day ({days_tracked} day tracked)."
        )
        return {
            "window_days": window_days,
            "snapshot_count": count,
            "days_tracked": days_tracked,
            "current_price": cur,
            "currency": currency,
            "min_price": min_p,
            "max_price": max_p,
            "avg_price": avg_p,
            "median_price": median_p,
            "volatility_pct": volatility_pct,
            "percentile_rank": percentile_rank,
            "pct_from_low": pct_from_low,
            "pct_from_high": pct_from_high,
            "pct_vs_avg": pct_vs_avg,
            "trend_30d": trend_30d,
            "trend_change_pct": trend_change_pct,
            "score": 50,
            "verdict": "TRACKING",
            "should_buy": None,
            "confidence": "low",
            "summary": "Not enough multi-day price history yet to give a confident buy/wait call.",
            "reasons": [
                obs_msg,
                "Keep tracking daily, import historical CSV prices, or load a 1-year demo curve.",
            ],
        }

    # Weighted buy score (0..100).
    if max_p > min_p:
        range_pos = (cur - min_p) / (max_p - min_p)
        range_score = (0.5 - range_pos) * 70.0  # [-35, +35]
    else:
        range_score = 0.0

    avg_score = max(-15.0, min(15.0, -pct_vs_avg * 0.75))

    trend_score = 0.0
    if trend_30d == "dropping":
        trend_score = 6.0
    elif trend_30d == "rising":
        trend_score = -6.0

    raw_score = 50.0 + range_score + avg_score + trend_score
    score = int(max(0, min(100, round(raw_score))))

    # Handle completely flat price series cleanly.
    if math.isclose(max_p, min_p, abs_tol=0.01):
        verdict = "FAIR PRICE"
        should_buy: bool | None = True
        summary = f"Price has stayed steady at {currency} {cur:.2f} over {days_tracked} days."
    elif score >= 70:
        verdict = "BUY NOW"
        should_buy = True
        summary = f"Great time to buy — price is near its {window_days}-day low."
    elif score >= 52:
        verdict = "GOOD DEAL"
        should_buy = True
        summary = f"Solid deal — currently below its {window_days}-day average."
    elif score >= 30:
        verdict = "WAIT"
        should_buy = False
        summary = "Consider waiting — price is near or above its usual level."
    else:
        verdict = "OVERPRICED"
        should_buy = False
        summary = f"Better to wait — price is near its {window_days}-day peak."

    reasons: list[str] = []
    if max_p > min_p:
        if pct_from_low <= 3.0:
            reasons.append(
                f"At or within {pct_from_low:.1f}% of its {window_days}-day low "
                f"({currency} {min_p:.2f})."
            )
        elif pct_from_high >= -3.0:
            reasons.append(
                f"Within {abs(pct_from_high):.1f}% of its {window_days}-day high "
                f"({currency} {max_p:.2f})."
            )
        else:
            reasons.append(
                f"Priced in the {percentile_rank:.0f}th percentile of its "
                f"{currency} {min_p:.2f}–{max_p:.2f} range."
            )

    if pct_vs_avg < -1.0:
        reasons.append(
            f"{abs(pct_vs_avg):.1f}% cheaper than the {window_days}-day average "
            f"({currency} {avg_p:.2f})."
        )
    elif pct_vs_avg > 1.0:
        reasons.append(
            f"{pct_vs_avg:.1f}% above the {window_days}-day average ({currency} {avg_p:.2f})."
        )
    else:
        reasons.append(f"Right around the {window_days}-day average ({currency} {avg_p:.2f}).")

    if trend_30d == "dropping":
        reasons.append(f"Down {abs(trend_change_pct):.1f}% over the last 30 days.")
    elif trend_30d == "rising":
        reasons.append(f"Up {trend_change_pct:.1f}% over the last 30 days.")

    if volatility_pct >= 12.0:
        reasons.append(
            f"High price volatility ({volatility_pct:.1f}%): discounts happen frequently."
        )

    if confidence == "low":
        reasons.append(
            f"Low confidence: only {count} snapshots across {days_tracked} day(s) tracked."
        )

    return {
        "window_days": window_days,
        "snapshot_count": count,
        "days_tracked": days_tracked,
        "current_price": cur,
        "currency": currency,
        "min_price": min_p,
        "max_price": max_p,
        "avg_price": avg_p,
        "median_price": median_p,
        "volatility_pct": volatility_pct,
        "percentile_rank": percentile_rank,
        "pct_from_low": pct_from_low,
        "pct_from_high": pct_from_high,
        "pct_vs_avg": pct_vs_avg,
        "trend_30d": trend_30d,
        "trend_change_pct": trend_change_pct,
        "score": score,
        "verdict": verdict,
        "should_buy": should_buy,
        "confidence": confidence,
        "summary": summary,
        "reasons": reasons,
    }
