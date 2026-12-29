"""Async Playwright browser lifecycle helper with performance optimizations."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from playwright.async_api import Browser, BrowserContext, Page, Route, async_playwright

from pricepulse.config import Settings

BLOCKED_RESOURCE_TYPES = {"image", "media", "font"}


async def _block_heavy_resources(route: Route) -> None:
    if route.request.resource_type in BLOCKED_RESOURCE_TYPES:
        await route.abort()
    else:
        await route.continue_()


@asynccontextmanager
async def open_browser_context(settings: Settings) -> AsyncIterator[BrowserContext]:
    """Launch headless Chromium and yield a configured BrowserContext."""
    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(headless=settings.headless)
        context = await browser.new_context(
            user_agent=settings.user_agent,
            viewport={"width": 1280, "height": 800},
            locale="en-GB",
        )
        context.set_default_timeout(settings.timeout_ms)
        await context.route("**/*", _block_heavy_resources)
        try:
            yield context
        finally:
            await context.close()
            await browser.close()


@asynccontextmanager
async def open_page(context: BrowserContext) -> AsyncIterator[Page]:
    """Open and cleanly close a single Playwright page."""
    page = await context.new_page()
    try:
        yield page
    finally:
        await page.close()
