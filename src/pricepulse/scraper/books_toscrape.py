"""Playwright scraper adapter for books.toscrape.com."""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.async_api import BrowserContext, Page

from pricepulse.config import TargetConfig
from pricepulse.models import ScrapedProduct
from pricepulse.scraper.base import (
    BaseScraper,
    check_robots_allowed,
    extract_external_id,
    is_in_stock,
    parse_price,
    parse_rating,
)
from pricepulse.scraper.browser import open_browser_context, open_page

logger = logging.getLogger(__name__)


def parse_books_page_html(
    html: str,
    page_url: str,
    category: str,
    source: str = "books_toscrape",
) -> tuple[list[ScrapedProduct], str | None]:
    """Parse a category listing page HTML into products and an optional next-page URL."""
    soup = BeautifulSoup(html, "html.parser")
    products: list[ScrapedProduct] = []

    for card in soup.select("article.product_pod"):
        title_el = card.select_one("h3 a")
        price_el = card.select_one("p.price_color")
        avail_el = card.select_one("p.instock.availability")
        rating_el = card.select_one("p.star-rating")
        img_el = card.select_one("div.image_container img")

        if title_el is None or price_el is None:
            continue

        raw_href = str(title_el.get("href", "")).strip()
        product_url = urljoin(page_url, raw_href)
        title = str(title_el.get("title") or title_el.get_text(strip=True)).strip()
        price, currency = parse_price(price_el.get_text(strip=True))
        availability = avail_el.get_text(" ", strip=True) if avail_el else "In stock"
        rating = parse_rating(rating_el.get("class") if rating_el else None)
        img_src = str(img_el.get("src", "")).strip() if img_el else ""
        image_url = urljoin(page_url, img_src) if img_src else None

        products.append(
            ScrapedProduct(
                external_id=extract_external_id(product_url),
                source=source,
                title=title,
                url=product_url,
                category=category,
                price=price,
                currency=currency,
                availability=availability,
                in_stock=is_in_stock(availability),
                rating=rating,
                image_url=image_url,
            )
        )

    next_link = soup.select_one("li.next a")
    next_url = urljoin(page_url, str(next_link.get("href"))) if next_link else None
    return products, next_url


class BooksToScrapeScraper(BaseScraper):
    """Async Playwright scraper supporting pagination, retries, and polite delays."""

    adapter_name = "books_toscrape"

    async def _fetch_html_with_retry(self, page: Page, url: str) -> str:
        last_error: Exception | None = None
        for attempt in range(1, self.settings.max_retries + 1):
            try:
                response = await page.goto(url, wait_until="domcontentloaded")
                if response is not None and response.status >= 400:
                    raise RuntimeError(f"HTTP {response.status} for {url}")
                await page.wait_for_selector(
                    "article.product_pod", timeout=self.settings.timeout_ms
                )
                return await page.content()
            except Exception as exc:
                last_error = exc
                wait_seconds = min(2 ** (attempt - 1), 8)
                logger.warning(
                    "Attempt %d/%d failed for %s (%s). Retrying in %ss.",
                    attempt,
                    self.settings.max_retries,
                    url,
                    exc,
                    wait_seconds,
                )
                if attempt < self.settings.max_retries:
                    await asyncio.sleep(wait_seconds)
        raise RuntimeError(f"Failed to scrape {url}: {last_error}")

    async def scrape_with_context(
        self, context: BrowserContext, target: TargetConfig
    ) -> list[ScrapedProduct]:
        """Scrape target pages reusing an existing Playwright BrowserContext."""
        if self.settings.respect_robots_txt:
            allowed = await check_robots_allowed(target.url, self.settings.user_agent)
            if not allowed:
                logger.warning("Skipping %s: disallowed by robots.txt", target.url)
                return []

        collected: list[ScrapedProduct] = []
        current_url: str | None = target.url

        async with open_page(context) as page:
            for page_num in range(1, target.max_pages + 1):
                if not current_url:
                    break
                logger.info(
                    "Scraping target=%s category=%s page=%d/%d url=%s",
                    target.name,
                    target.category,
                    page_num,
                    target.max_pages,
                    current_url,
                )
                html = await self._fetch_html_with_retry(page, current_url)
                items, next_url = parse_books_page_html(
                    html=html,
                    page_url=current_url,
                    category=target.category,
                    source=self.adapter_name,
                )
                collected.extend(items)
                current_url = next_url

                if current_url and page_num < target.max_pages:
                    await asyncio.sleep(self.settings.request_delay_seconds)

        logger.info("Finished target=%s: collected %d products", target.name, len(collected))
        return collected

    async def scrape(self, target: TargetConfig) -> list[ScrapedProduct]:
        """Standalone scrape opening a dedicated Playwright browser context."""
        async with open_browser_context(self.settings) as context:
            return await self.scrape_with_context(context, target)
