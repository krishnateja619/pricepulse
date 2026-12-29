"""URL-based product tracker for Amazon, Flipkart, Myntra, and generic stores.

Uses a multi-strategy extraction pipeline:
1. Store-specific CSS selectors (Amazon, Flipkart, Myntra)
2. Schema.org JSON-LD Product structured data
3. OpenGraph / meta tag fallback

Note: Never attempts to bypass CAPTCHAs, bot challenges, or login gates.
When a site serves a block/challenge page, raises ``BlockedBySiteError`` with
a clear user-facing message.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup
from playwright.async_api import Page

from pricepulse.config import Settings
from pricepulse.models import ScrapedProduct
from pricepulse.scraper.base import (
    check_robots_allowed,
    extract_external_id,
    is_in_stock,
    parse_price,
)
from pricepulse.scraper.browser import open_browser_context, open_page

logger = logging.getLogger(__name__)

# Tracking query params stripped when canonicalizing URLs.
_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "ref_",
    "tag",
    "qid",
    "sr",
    "keywords",
    "crid",
    "sprefix",
    "dib",
    "dib_tag",
    "lid",
    "otracker",
    "otracker1",
    "fm",
    "ppt",
    "ppn",
    "ssid",
    "qhref",
    "gclid",
    "fbclid",
}

_AMAZON_ASIN_RE = re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)", re.IGNORECASE)
_MYNTRA_ID_RE = re.compile(r"/(\d{5,12})/buy(?:[/?]|$)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?")

_BLOCK_SIGNATURES = (
    "enter the characters you see below",
    "type the characters you see in this image",
    "sorry, we just need to make sure you're not a robot",
    "automated access to amazon data",
    "captcha",
    "verify you are human",
    "access denied",
    "are you a human",
    "unusual traffic from your computer",
    "request blocked",
)

# Default currency inferred from store TLD when symbol is missing.
_STORE_DEFAULT_CURRENCY: dict[str, str] = {
    "amazon": "INR",
    "flipkart": "INR",
    "myntra": "INR",
    "generic": "INR",
    "books_toscrape": "GBP",
}


class BlockedBySiteError(RuntimeError):
    """Raised when the target site returns a CAPTCHA, robot check, or access block."""


class ProductExtractionError(RuntimeError):
    """Raised when a product page loads but price/title metadata cannot be extracted."""


def detect_store(url: str) -> str:
    """Identify the store adapter key from a product URL's hostname."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if "amazon." in host or host == "amzn.in" or host == "amzn.to":
        return "amazon"
    if "flipkart." in host or host == "fkrt.it":
        return "flipkart"
    if "myntra." in host:
        return "myntra"
    if "books.toscrape.com" in host:
        return "books_toscrape"
    return "generic"


def infer_default_currency(url: str, store: str) -> str:
    """Infer default currency code from domain TLD or store name."""
    host = (urlparse(url).hostname or "").lower()
    if host.endswith(".in") or host == "amzn.in":
        return "INR"
    if host.endswith(".co.uk"):
        return "GBP"
    if host.endswith(".com"):
        return "USD" if store == "amazon" else _STORE_DEFAULT_CURRENCY.get(store, "USD")
    if host.endswith((".de", ".fr", ".es", ".it", ".eu")):
        return "EUR"
    return _STORE_DEFAULT_CURRENCY.get(store, "INR")


def canonicalize_product_url(url: str) -> str:
    """Validate and clean noisy tracking parameters from a product URL."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Please provide a valid http(s) product URL.")

    store = detect_store(cleaned)
    # Amazon canonical product URL: strip everything after /dp/ASIN.
    if store == "amazon":
        match = _AMAZON_ASIN_RE.search(parsed.path)
        if match:
            asin = match.group(1).upper()
            return urlunparse((parsed.scheme, parsed.netloc, f"/dp/{asin}", "", "", ""))

    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    new_query = urlencode(kept_params) if kept_params else ""
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", new_query, ""))


def extract_store_product_id(url: str, store: str) -> str:
    """Extract a stable store-specific product identifier (ASIN, pid, style ID)."""
    parsed = urlparse(url)
    if store == "amazon":
        match = _AMAZON_ASIN_RE.search(parsed.path)
        if match:
            return match.group(1).upper()
    elif store == "flipkart":
        for k, v in parse_qsl(parsed.query):
            if k.lower() == "pid" and v:
                return v
    elif store == "myntra":
        match = _MYNTRA_ID_RE.search(parsed.path)
        if match:
            return match.group(1)
    return extract_external_id(url)


def detect_block_page(html: str, page_title: str = "") -> str | None:
    """Return the matched block signature if the page is a bot-check/CAPTCHA wall."""
    haystack = f"{page_title}\n{html[:8000]}".lower()
    # Avoid false positives on real product pages that simply mention "captcha" in scripts.
    soup = BeautifulSoup(html[:12000], "html.parser")
    text_sample = f"{page_title}\n{soup.get_text(' ', strip=True)}".lower()
    if len(text_sample) > 4500:
        return None
    for sig in _BLOCK_SIGNATURES:
        if sig in text_sample or (len(html) < 6000 and sig in haystack):
            return sig
    return None


def _parse_amount_with_default(raw: str | int | float, default_currency: str) -> tuple[float, str]:
    if isinstance(raw, (int, float)):
        return round(float(raw), 2), default_currency
    text = str(raw).strip()
    if any(sym in text for sym in ("£", "$", "€", "₹")):
        return parse_price(text)
    match = _NUMBER_RE.search(text)
    if not match:
        raise ValueError(f"Unable to parse price from {raw!r}")
    return round(float(match.group(0).replace(",", "")), 2), default_currency


def _first_text(soup: BeautifulSoup, selectors: list[str]) -> str | None:
    for selector in selectors:
        el = soup.select_one(selector)
        if el is not None:
            txt = el.get_text(" ", strip=True)
            if txt:
                return txt
    return None


def _first_attr(soup: BeautifulSoup, selectors: list[tuple[str, str]]) -> str | None:
    for selector, attr in selectors:
        el = soup.select_one(selector)
        if el is not None:
            val = el.get(attr)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _parse_rating_value(raw: Any) -> int | None:
    if raw is None:
        return None
    match = re.search(r"([0-5](?:\.[0-9]+)?)", str(raw))
    if not match:
        return None
    val = round(float(match.group(1)))
    return max(1, min(5, val)) if val >= 1 else None


def _iter_jsonld_products(soup: BeautifulSoup) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
        elif isinstance(node, dict):
            raw_type = node.get("@type", "")
            types = raw_type if isinstance(raw_type, list) else [raw_type]
            if any(str(t).lower() == "product" for t in types):
                found.append(node)
            if "@graph" in node:
                _walk(node["@graph"])

    for script in soup.select('script[type="application/ld+json"]'):
        raw = script.string or script.get_text(strip=True)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        _walk(data)
    return found


def _extract_from_jsonld(soup: BeautifulSoup, default_currency: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    products = _iter_jsonld_products(soup)
    if not products:
        return result

    prod = products[0]
    if prod.get("name"):
        result["title"] = str(prod["name"]).strip()
    if prod.get("category"):
        result["category"] = str(prod["category"]).strip()

    image = prod.get("image")
    if isinstance(image, list) and image:
        result["image_url"] = str(image[0]).strip()
    elif isinstance(image, str):
        result["image_url"] = image.strip()

    agg_rating = prod.get("aggregateRating")
    if isinstance(agg_rating, dict) and agg_rating.get("ratingValue") is not None:
        result["rating"] = _parse_rating_value(agg_rating["ratingValue"])

    offers = prod.get("offers")
    if isinstance(offers, list):
        offer_list = offers
    elif isinstance(offers, dict):
        offer_list = [offers]
    else:
        offer_list = []
    for offer in offer_list:
        if not isinstance(offer, dict):
            continue
        raw_price = offer.get("price")
        if raw_price is None:
            raw_price = offer.get("lowPrice")
        if raw_price is not None:
            currency = str(offer.get("priceCurrency") or default_currency).upper()
            try:
                amount, _ = _parse_amount_with_default(raw_price, currency)
                result["price"] = amount
                result["currency"] = currency
            except ValueError:
                pass
        avail = str(offer.get("availability") or "")
        if avail:
            if "outofstock" in avail.lower() or "discontinued" in avail.lower():
                result["availability"] = "Out of stock"
                result["in_stock"] = False
            elif "instock" in avail.lower():
                result["availability"] = "In stock"
                result["in_stock"] = True
        if "price" in result:
            break
    return result


def _extract_from_meta(soup: BeautifulSoup, default_currency: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    title = _first_attr(
        soup,
        [
            ('meta[property="og:title"]', "content"),
            ('meta[name="twitter:title"]', "content"),
        ],
    )
    if title:
        result["title"] = title

    image = _first_attr(
        soup,
        [
            ('meta[property="og:image"]', "content"),
            ('meta[name="twitter:image"]', "content"),
        ],
    )
    if image:
        result["image_url"] = image

    currency = (
        _first_attr(
            soup,
            [
                ('meta[property="product:price:currency"]', "content"),
                ('meta[property="og:price:currency"]', "content"),
            ],
        )
        or default_currency
    ).upper()

    raw_price = _first_attr(
        soup,
        [
            ('meta[property="product:price:amount"]', "content"),
            ('meta[property="og:price:amount"]', "content"),
            ('meta[itemprop="price"]', "content"),
        ],
    )
    if raw_price:
        try:
            amount, parsed_cur = _parse_amount_with_default(raw_price, currency)
            result["price"] = amount
            result["currency"] = parsed_cur
        except ValueError:
            pass
    return result


def _extract_store_selectors(
    soup: BeautifulSoup, store: str, default_currency: str
) -> dict[str, Any]:
    result: dict[str, Any] = {}

    if store == "amazon":
        title = _first_text(soup, ["#productTitle", "h1 span#title", "h1"])
        raw_price = _first_text(
            soup,
            [
                "#corePriceDisplay_desktop_feature_div span.a-price span.a-offscreen",
                "#corePrice_feature_div span.a-price span.a-offscreen",
                "span.priceToPay span.a-offscreen",
                "span.a-price span.a-offscreen",
                "#priceblock_ourprice",
                "#priceblock_dealprice",
            ],
        )
        avail = _first_text(soup, ["#availability span", "#availability"])
        rating_raw = _first_text(soup, ["#acrPopover span.a-icon-alt", "span.a-icon-alt"])
        image = _first_attr(
            soup,
            [
                ("#landingImage", "src"),
                ("#imgBlkFront", "src"),
            ],
        )
        if title:
            result["title"] = title
        if raw_price:
            amount, cur = _parse_amount_with_default(raw_price, default_currency)
            result["price"] = amount
            result["currency"] = cur
        if avail:
            result["availability"] = avail
            result["in_stock"] = is_in_stock(avail) and "currently unavailable" not in avail.lower()
        if rating_raw:
            result["rating"] = _parse_rating_value(rating_raw)
        if image:
            result["image_url"] = image

    elif store == "flipkart":
        title = _first_text(soup, ["span.VU-ZEz", "span.B_NuCI", "h1._6EBuvT", "h1"])
        raw_price = _first_text(soup, ["div.Nx9bqj.CxhGGd", "div.Nx9bqj", "div._30jeq3._16Jk6d"])
        avail = _first_text(soup, ["div.Z8JjpR", "div._16FRp0", "div._2d0we9"])
        rating_raw = _first_text(soup, ["div.XQDdHH", "div._3LWZlK"])
        image = _first_attr(
            soup,
            [
                ("img.DByuf4", "src"),
                ("img._396cs4", "src"),
            ],
        )
        if title:
            result["title"] = title
        if raw_price:
            amount, cur = _parse_amount_with_default(raw_price, default_currency)
            result["price"] = amount
            result["currency"] = cur
        if avail:
            lower_avail = avail.lower()
            result["availability"] = avail
            result["in_stock"] = "sold out" not in lower_avail and "out of stock" not in lower_avail
        if rating_raw:
            result["rating"] = _parse_rating_value(rating_raw)
        if image:
            result["image_url"] = image

    elif store == "myntra":
        brand = _first_text(soup, ["h1.pdp-title"])
        name = _first_text(soup, ["h1.pdp-name"])
        if brand and name:
            result["title"] = f"{brand} {name}".strip()
        elif name or brand:
            result["title"] = (name or brand or "").strip()

        raw_price = _first_text(soup, ["span.pdp-price strong", "span.pdp-price"])
        rating_raw = _first_text(soup, ["div.index-overallRating div"])
        if raw_price:
            amount, cur = _parse_amount_with_default(raw_price, default_currency)
            result["price"] = amount
            result["currency"] = cur
        if rating_raw:
            result["rating"] = _parse_rating_value(rating_raw)
        if soup.select_one("div.size-buttons-out-of-stock"):
            result["availability"] = "Out of stock"
            result["in_stock"] = False

    return result


def extract_product_from_html(
    html: str,
    url: str,
    category_override: str | None = None,
) -> ScrapedProduct:
    """Extract normalized product metadata from a single product page HTML."""
    canonical_url = canonicalize_product_url(url)
    store = detect_store(canonical_url)
    default_currency = infer_default_currency(canonical_url, store)

    soup = BeautifulSoup(html, "html.parser")
    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""

    matched_block = detect_block_page(html, page_title)
    if matched_block:
        raise BlockedBySiteError(
            f"{store.title()} returned a bot-check or access-block page ({matched_block!r}). "
            "PricePulse does not bypass CAPTCHAs. You can retry later or save the link with a "
            "manual price."
        )

    store_data = _extract_store_selectors(soup, store, default_currency)
    jsonld_data = _extract_from_jsonld(soup, default_currency)
    meta_data = _extract_from_meta(soup, default_currency)

    def _pick(key: str, default: Any = None) -> Any:
        for layer in (store_data, jsonld_data, meta_data):
            if layer.get(key) is not None and layer.get(key) != "":
                return layer[key]
        return default

    title = _pick("title") or page_title
    price = _pick("price")

    if not title:
        raise ProductExtractionError(f"Could not extract a product title from {canonical_url}.")
    if price is None or float(price) <= 0:
        raise ProductExtractionError(
            f"Could not find a valid product price on {canonical_url}. "
            "The site layout may have changed or require JavaScript/login."
        )

    default_category = store.title() if store != "generic" else "Tracked Link"
    category = (category_override or "").strip() or _pick("category") or default_category

    return ScrapedProduct(
        external_id=extract_store_product_id(canonical_url, store),
        source=store,
        title=str(title).strip()[:220],
        url=canonical_url,
        category=str(category).strip()[:80],
        price=round(float(price), 2),
        currency=str(_pick("currency", default_currency)).upper(),
        availability=str(_pick("availability", "In stock")).strip()[:80],
        in_stock=bool(_pick("in_stock", True)),
        rating=_pick("rating"),
        image_url=_pick("image_url"),
    )


async def _fetch_html_fast_httpx(url: str, settings: Settings) -> tuple[int, str]:
    """Perform a fast, lightweight HTTP GET before falling back to Chromium."""
    timeout_s = min(max(settings.timeout_ms / 1000.0, 5.0), 10.0)
    headers = {
        "User-Agent": settings.user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en-GB;q=0.9,en;q=0.8",
    }
    async with httpx.AsyncClient(
        timeout=timeout_s,
        follow_redirects=True,
        headers=headers,
    ) as client:
        resp = await client.get(url)
        return resp.status_code, resp.text


async def _fetch_product_page_html(page: Page, url: str, settings: Settings) -> str:
    """Load a product page with bounded timeout for interactive UI responsiveness."""
    nav_timeout_ms = min(settings.timeout_ms, 15000)
    page.set_default_timeout(nav_timeout_ms)
    response = await page.goto(url, wait_until="domcontentloaded", timeout=nav_timeout_ms)
    if response is not None and response.status in (403, 429, 503):
        raise BlockedBySiteError(
            f"Site returned HTTP {response.status} for {url}. "
            "Please try again later or add the price manually."
        )
    if response is not None and response.status >= 400:
        raise RuntimeError(f"HTTP {response.status} for {url}")
    # Brief settle for client-rendered prices (e.g., Myntra/Flipkart hydration).
    await page.wait_for_timeout(1200)
    return await page.content()


def _scrape_with_playwright_in_thread(
    canonical_url: str,
    settings: Settings,
    category_override: str | None,
) -> ScrapedProduct:
    """Run Playwright in a dedicated event loop so it works on Windows Uvicorn.

    On Windows, Uvicorn often uses SelectorEventLoop, which does not support
    asyncio subprocesses required by Playwright. Running in a worker thread
    with ProactorEventLoop avoids NotImplementedError and hangs.
    """

    async def _runner() -> ScrapedProduct:
        async with open_browser_context(settings) as context, open_page(context) as page:
            html = await _fetch_product_page_html(page, canonical_url, settings)
            return extract_product_from_html(
                html=html,
                url=canonical_url,
                category_override=category_override,
            )

    if sys.platform == "win32":
        loop = asyncio.ProactorEventLoop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(_runner())
        finally:
            loop.close()
    return asyncio.run(_runner())


async def scrape_product_url(
    url: str,
    settings: Settings,
    category_override: str | None = None,
) -> ScrapedProduct:
    """Fetch a single product URL (fast HTTP first, then Playwright fallback)."""
    canonical_url = canonicalize_product_url(url)
    logger.info("Tracking URL: %s", canonical_url)

    if settings.respect_robots_txt:
        allowed = await check_robots_allowed(canonical_url, settings.user_agent, timeout_s=5.0)
        if not allowed:
            raise BlockedBySiteError(
                f"robots.txt disallows automated access to {canonical_url}. "
                "You can still save the link with a manual current price."
            )

    # 1. Fast path: lightweight HTTP fetch (returns in ~1s if SSR/JSON-LD is present).
    try:
        status_code, html = await _fetch_html_fast_httpx(canonical_url, settings)
        logger.info("Fast HTTP fetch returned %s for %s", status_code, canonical_url)
        if status_code in (403, 429, 503):
            raise BlockedBySiteError(
                f"Site returned HTTP {status_code} for {canonical_url}. "
                "PricePulse does not bypass bot blocks — use Manual price fallback to save it."
            )
        if 200 <= status_code < 300 and html:
            return extract_product_from_html(
                html=html,
                url=canonical_url,
                category_override=category_override,
            )
    except BlockedBySiteError:
        raise
    except ProductExtractionError as exc:
        logger.info("HTTP HTML lacked price (%s); trying Playwright fallback.", exc)
    except Exception as exc:
        logger.info("Fast HTTP fetch failed (%s); trying Playwright fallback.", exc)

    # 2. Fallback: headless Playwright in a dedicated thread/loop with a hard timeout.
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                _scrape_with_playwright_in_thread,
                canonical_url,
                settings,
                category_override,
            ),
            timeout=25.0,
        )
    except asyncio.TimeoutError as exc:
        raise RuntimeError(
            f"Timed out waiting for {canonical_url} to load. "
            "The site may be slow or blocking automated browsers — try Manual price fallback."
        ) from exc
    except Exception as exc:
        msg = str(exc)
        if "Executable doesn't exist" in msg or "playwright install" in msg.lower():
            raise RuntimeError(
                "Playwright Chromium is not installed yet. Double-click 'Install Live Scraper.bat' "
                "once, or use Manual price fallback."
            ) from exc
        raise
