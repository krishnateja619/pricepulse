"""Unit tests for HTML parsing and normalization utilities."""

from __future__ import annotations

from pathlib import Path

import pytest

from pricepulse.scraper.base import extract_external_id, is_in_stock, parse_price, parse_rating
from pricepulse.scraper.books_toscrape import parse_books_page_html

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("£51.77", (51.77, "GBP")),
        ("$1,299.99", (1299.99, "USD")),
        ("€19.50", (19.5, "EUR")),
        ("₹499", (499.0, "INR")),
    ],
)
def test_parse_price(raw: str, expected: tuple[float, str]) -> None:
    assert parse_price(raw) == expected


def test_parse_price_invalid() -> None:
    with pytest.raises(ValueError, match="Unable to parse price"):
        parse_price("N/A")


@pytest.mark.parametrize(
    ("classes", "expected"),
    [
        (["star-rating", "One"], 1),
        ("star-rating Three", 3),
        (["star-rating", "Five"], 5),
        (None, None),
    ],
)
def test_parse_rating(classes: list[str] | str | None, expected: int | None) -> None:
    assert parse_rating(classes) == expected


def test_is_in_stock() -> None:
    assert is_in_stock("In stock (18 available)") is True
    assert is_in_stock("Out of stock") is False
    assert is_in_stock("Currently unavailable") is False


def test_extract_external_id() -> None:
    url = "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
    assert extract_external_id(url) == "a-light-in-the-attic_1000"


def test_parse_books_page_html() -> None:
    html = (FIXTURES_DIR / "books_sample.html").read_text(encoding="utf-8")
    page_url = "https://books.toscrape.com/catalogue/category/books/science_22/index.html"

    products, next_url = parse_books_page_html(html=html, page_url=page_url, category="Science")

    assert len(products) == 2
    assert products[0].title == "A Light in the Attic"
    assert products[0].price == 51.77
    assert products[0].currency == "GBP"
    assert products[0].rating == 3
    assert products[0].in_stock is True
    assert products[0].category == "Science"

    assert products[1].title == "Tipping the Velvet"
    assert products[1].rating == 5
    assert products[1].in_stock is False

    assert next_url == "https://books.toscrape.com/catalogue/category/books/science_22/page-2.html"
