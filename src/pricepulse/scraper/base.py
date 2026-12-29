"""Shared scraper abstractions, parsing utilities, and robots.txt checker."""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from pricepulse.config import Settings, TargetConfig
from pricepulse.models import ScrapedProduct

logger = logging.getLogger(__name__)

CURRENCY_MAP: dict[str, str] = {
    "£": "GBP",
    "$": "USD",
    "€": "EUR",
    "₹": "INR",
}

RATING_MAP: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
}

_PRICE_RE = re.compile(r"([£$€₹])?\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)")


def parse_price(raw: str) -> tuple[float, str]:
    """Parse a raw price string such as '£51.77' into (51.77, 'GBP')."""
    cleaned = raw.strip()
    match = _PRICE_RE.search(cleaned)
    if not match:
        raise ValueError(f"Unable to parse price from {raw!r}")
    symbol, number_str = match.group(1), match.group(2)
    currency = CURRENCY_MAP.get(symbol or "", "GBP")
    amount = round(float(number_str.replace(",", "")), 2)
    return amount, currency


def parse_rating(classes: list[str] | str | None) -> int | None:
    """Parse star rating word class (e.g. 'star-rating Three') into 1..5."""
    if classes is None:
        return None
    tokens = classes if isinstance(classes, list) else classes.split()
    for token in tokens:
        lower = token.strip().lower()
        if lower in RATING_MAP:
            return RATING_MAP[lower]
    return None


def is_in_stock(availability_text: str) -> bool:
    """Determine stock availability from normalized status text."""
    lower = availability_text.strip().lower()
    if "out of stock" in lower or "unavailable" in lower:
        return False
    return "in stock" in lower or "available" in lower


def extract_external_id(url: str) -> str:
    """Extract a stable product identifier from a product URL."""
    path = urlparse(url).path.rstrip("/")
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2 and parts[-1] == "index.html":
        return parts[-2]
    return parts[-1] if parts else url


async def check_robots_allowed(target_url: str, user_agent: str, timeout_s: float = 10.0) -> bool:
    """Check whether scraping target_url is allowed by robots.txt.

    If robots.txt is missing (404) or unreachable due to a transient error,
    logs a warning and defaults to True to keep sandbox runs resilient.
    """
    parsed = urlparse(target_url)
    robots_url = urljoin(f"{parsed.scheme}://{parsed.netloc}", "/robots.txt")
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.get(robots_url, headers={"User-Agent": user_agent})
        if resp.status_code == 404:
            return True
        if resp.status_code >= 400:
            logger.warning("robots.txt returned HTTP %s for %s", resp.status_code, robots_url)
            return True
        parser = RobotFileParser()
        parser.parse(resp.text.splitlines())
        return parser.can_fetch(user_agent, target_url)
    except Exception as exc:
        logger.warning("Could not fetch robots.txt (%s): %s", robots_url, exc)
        return True


class BaseScraper(ABC):
    """Abstract interface implemented by all site-specific scraper adapters."""

    adapter_name: str = "base"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @abstractmethod
    async def scrape(self, target: TargetConfig) -> list[ScrapedProduct]:
        """Scrape normalized products for the given target configuration."""
