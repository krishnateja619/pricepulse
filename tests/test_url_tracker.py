"""Unit and API tests for Amazon, Flipkart, Myntra, and generic URL tracking."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from pricepulse.scraper.url_tracker import (
    BlockedBySiteError,
    canonicalize_product_url,
    detect_store,
    extract_product_from_html,
    extract_store_product_id,
)


def test_detect_store() -> None:
    assert detect_store("https://www.amazon.in/dp/B0CHX1W1XY") == "amazon"
    assert detect_store("https://www.flipkart.com/apple-iphone/p/itm123?pid=MOB123") == "flipkart"
    assert detect_store("https://www.myntra.com/tshirts/puma/12345678/buy") == "myntra"
    assert detect_store("https://example-shop.com/product/widget") == "generic"


def test_canonicalize_and_extract_ids() -> None:
    amazon_url = (
        "https://www.amazon.in/Apple-iPhone-15-128-GB/dp/B0CHX1W1XY"
        "?ref=sr_1_1&utm_source=test&tag=abc-21"
    )
    clean_amz = canonicalize_product_url(amazon_url)
    assert clean_amz == "https://www.amazon.in/dp/B0CHX1W1XY"
    assert extract_store_product_id(clean_amz, "amazon") == "B0CHX1W1XY"

    fk_url = "https://www.flipkart.com/item/p/itmabc?pid=MOBGTAG123&lid=LSTMOB&otracker=search"
    clean_fk = canonicalize_product_url(fk_url)
    assert "pid=MOBGTAG123" in clean_fk
    assert "otracker" not in clean_fk
    assert extract_store_product_id(clean_fk, "flipkart") == "MOBGTAG123"

    myntra_url = "https://www.myntra.com/sneakers/nike/23456789/buy?utm_campaign=sale"
    clean_myntra = canonicalize_product_url(myntra_url)
    assert clean_myntra == "https://www.myntra.com/sneakers/nike/23456789/buy"
    assert extract_store_product_id(clean_myntra, "myntra") == "23456789"


def test_extract_amazon_html() -> None:
    html = """
    <html><head><title>Amazon.in</title></head><body>
      <span id="productTitle">Sony WH-1000XM5 Wireless Headphones</span>
      <div id="corePriceDisplay_desktop_feature_div">
        <span class="a-price"><span class="a-offscreen">₹26,990.00</span></span>
      </div>
      <div id="availability"><span>In stock</span></div>
      <div id="acrPopover"><span class="a-icon-alt">4.6 out of 5 stars</span></div>
      <img id="landingImage" src="https://m.media-amazon.com/images/I/test.jpg" />
    </body></html>
    """
    item = extract_product_from_html(html, "https://www.amazon.in/dp/B09XS7JWHH")
    assert item.source == "amazon"
    assert item.external_id == "B09XS7JWHH"
    assert item.title == "Sony WH-1000XM5 Wireless Headphones"
    assert item.price == 26990.0
    assert item.currency == "INR"
    assert item.in_stock is True
    assert item.rating == 5


def test_extract_flipkart_html() -> None:
    html = """
    <html><head><title>Flipkart</title></head><body>
      <span class="VU-ZEz">Apple iPhone 15 (Blue, 128 GB)</span>
      <div class="Nx9bqj CxhGGd">₹58,999</div>
      <div class="XQDdHH">4.6</div>
    </body></html>
    """
    item = extract_product_from_html(
        html, "https://www.flipkart.com/apple-iphone-15/p/itm6ac?pid=MOBGTAGPTB3VS24W"
    )
    assert item.source == "flipkart"
    assert item.external_id == "MOBGTAGPTB3VS24W"
    assert item.price == 58999.0
    assert item.currency == "INR"
    assert item.rating == 5


def test_extract_myntra_jsonld_fallback() -> None:
    html = """
    <html>
      <head>
        <title>Buy Puma Men Running Shoes</title>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org/",
          "@type": "Product",
          "name": "Puma Men Velocity Nitro Shoes",
          "image": ["https://assets.myntassets.com/shoes.jpg"],
          "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.3"},
          "offers": {
            "@type": "Offer",
            "priceCurrency": "INR",
            "price": "5499",
            "availability": "https://schema.org/InStock"
          }
        }
        </script>
      </head>
      <body><h1 class="pdp-title">Puma</h1><h1 class="pdp-name">Velocity Nitro Shoes</h1></body>
    </html>
    """
    item = extract_product_from_html(html, "https://www.myntra.com/shoes/puma/23456789/buy")
    assert item.source == "myntra"
    assert item.external_id == "23456789"
    assert item.title == "Puma Velocity Nitro Shoes"
    assert item.price == 5499.0
    assert item.currency == "INR"
    assert item.in_stock is True
    assert item.rating == 4


def test_extract_generic_opengraph_fallback() -> None:
    html = """
    <html>
      <head>
        <meta property="og:title" content="Mechanical Keyboard Pro" />
        <meta property="product:price:amount" content="3499.00" />
        <meta property="product:price:currency" content="INR" />
      </head>
      <body></body>
    </html>
    """
    item = extract_product_from_html(html, "https://coolshop.in/products/mech-keyboard")
    assert item.source == "generic"
    assert item.title == "Mechanical Keyboard Pro"
    assert item.price == 3499.0
    assert item.currency == "INR"


def test_detect_captcha_block_page() -> None:
    blocked_html = """
    <html><head><title>Robot Check</title></head><body>
      <p>Sorry, we just need to make sure you're not a robot.</p>
      <p>Enter the characters you see below.</p>
    </body></html>
    """
    with pytest.raises(BlockedBySiteError, match="does not bypass CAPTCHAs"):
        extract_product_from_html(blocked_html, "https://www.amazon.in/dp/B0CHX1W1XY")


def test_track_manual_and_delete_api(client: TestClient) -> None:
    resp = client.post(
        "/api/products/track",
        json={
            "url": "https://www.flipkart.com/demo-shoe/p/itm123?pid=SHOE999&utm_source=ig",
            "category": "Footwear",
            "manual_title": "Demo Running Shoe",
            "manual_price": 2499.0,
            "manual_currency": "INR",
            "target_price": 2500.0,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["mode"] == "manual"
    assert data["product"]["source"] == "flipkart"
    assert data["product"]["external_id"] == "SHOE999"
    assert data["product"]["currency"] == "INR"
    assert data["alert_rule_id"] is not None
    assert data["alerts_triggered"] == 1

    pid = data["product"]["id"]
    del_resp = client.delete(f"/api/products/{pid}")
    assert del_resp.status_code == 204
    assert client.get(f"/api/products/{pid}").status_code == 404
