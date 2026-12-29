"""Playwright-based scraping adapters and orchestration runner."""

from pricepulse.scraper.base import BaseScraper
from pricepulse.scraper.books_toscrape import BooksToScrapeScraper, parse_books_page_html
from pricepulse.scraper.runner import run_scrape_job
from pricepulse.scraper.url_tracker import (
    BlockedBySiteError,
    ProductExtractionError,
    canonicalize_product_url,
    detect_store,
    extract_product_from_html,
    scrape_product_url,
)

__all__ = [
    "BaseScraper",
    "BlockedBySiteError",
    "BooksToScrapeScraper",
    "ProductExtractionError",
    "canonicalize_product_url",
    "detect_store",
    "extract_product_from_html",
    "parse_books_page_html",
    "run_scrape_job",
    "scrape_product_url",
]
