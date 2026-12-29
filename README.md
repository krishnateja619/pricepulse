# PricePulse — E-commerce Price & Trend Tracker

![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/Scraper-Playwright-2EAD33?logo=playwright&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?logo=sqlite&logoColor=white)

**PricePulse** is a production-style e-commerce price & trend monitoring platform built with **Playwright**, **FastAPI**, **SQLite**, **APScheduler**, and **GitHub Actions**. It tracks product prices, stock availability, star ratings, and historical price drops across multiple categories, triggers configurable alert rules, and exposes a REST API alongside a zero-dependency interactive web dashboard.

> Default scraping targets use [books.toscrape.com](https://books.toscrape.com/), an open, scraping-friendly sandbox storefront.

---

## Architecture

```mermaid
flowchart LR
    A[APScheduler / GitHub Actions Cron] --> B[Scrape Runner]
    B --> C[Async Playwright Browser]
    C -->|robots.txt + retries + pagination| D[Target Storefront]
    C --> E[HTML Parser & Normalizer]
    E --> F[(SQLite WAL Database)]
    F --> G[Alert Evaluator]
    G -->|Target price / % drop| H[Alert Events & Webhook]
    F --> I[FastAPI REST API]
    I --> J[Interactive Web Dashboard]
    I --> K[CSV / JSON Exports]
```

## Key Features

- **1-Year Price Analytics & Buy vs. Wait Advisor** — Computes 365-day low/average/high/median, percentile rank, 30-day trend, volatility, confidence level, and an explainable 0–100 verdict (`BUY NOW`, `GOOD DEAL`, `WAIT`, `OVERPRICED`). Supports **CSV history import** and clearly labeled **1-year simulated preview data** for newly added links.
- **Track Any Product Link** — Paste URLs from **Amazon (`amazon.in` / `amazon.com`)**, **Flipkart**, **Myntra**, or generic stores. Automatically normalizes URLs (strips tracking params while preserving IDs like ASIN and `pid`), extracts data via **store selectors → Schema.org JSON-LD → OpenGraph meta tags**, detects CAPTCHA/bot-block pages honestly without bypassing them, and offers a manual-price fallback.
- **Async Playwright Scraper** — Headless Chromium with resource blocking (`image`, `media`, `font`), exponential-backoff retries, polite delays, pagination, and `robots.txt` compliance.
- **Declarative Target Config** — Add or tune categories and page limits in `config/targets.yaml` without touching Python code.
- **Time-Series SQLite Storage** — WAL mode, foreign keys, indexed queries, historical `price_snapshots`, and min/max/previous-price tracking (preserving the last distinct price across unchanged re-scrapes).
- **Alert Engine** — Create global or per-product `target_price` and `percent_drop` rules with optional Slack/Discord/HTTP webhook notifications.
- **FastAPI REST API** — Paginated search/sort/filter, price history endpoints, category aggregations, alert CRUD, background scrape triggers, CSV/JSON streaming exports, and OpenAPI docs at `/docs`.
- **Interactive Dashboard** — Single-page dark-mode dashboard served at `/` with KPI cards, interactive SVG price-history curves, category breakdown bars, alert management, and one-click demo seeding.
- **Automated Scheduling & CI** — Run periodic scrapes via `APScheduler` locally/Docker or daily via `.github/workflows/scheduled_scrape.yml` (with SQLite cache persistence and CSV artifact uploads). Code quality and tests run on Python 3.10–3.12 via `.github/workflows/ci.yml`.

---

## Quick Start

### Windows (Double-Click Launch)

1. Double-click **`Start PricePulse.bat`** — it automatically creates `.venv`, installs dependencies (first run only), seeds 10 days of sample price history, starts the server, and opens the dashboard at **http://127.0.0.1:8000**.
2. *(Optional, for live scraping)* Double-click **`Install Live Scraper.bat`** once to download Playwright's Chromium browser, then click **Run Live Scrape** in the dashboard or double-click **`Run Live Scrape.bat`**.

### 1. Manual setup (all platforms)

```bash
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

pip install -e ".[dev]"
playwright install chromium
```

### 2. Explore instantly with demo data (offline)

```bash
pricepulse seed --days 10
pricepulse serve
```

Open **http://127.0.0.1:8000** for the dashboard or **http://127.0.0.1:8000/docs** for interactive Swagger API docs.

### 3. Run a live Playwright scrape

```bash
# Track a single product link (Amazon, Flipkart, Myntra, etc.) with optional target alert
pricepulse track "https://www.amazon.in/dp/B0CHX1W1XY" --target-price 55000

# Scrape all enabled targets from config/targets.yaml
pricepulse scrape

# Scrape a single target with page override
pricepulse scrape --target books-science --max-pages 1

# Export tracked catalog to CSV or JSON
pricepulse export --format csv --output data/latest_prices.csv
pricepulse export --format json --output data/latest_prices.json

# Run the standalone periodic scheduler
pricepulse schedule
```

### 4. Run with Docker Compose

```bash
docker compose up --build
```

The container starts FastAPI on port `8000` with persistent SQLite volume storage and automatic background scraping enabled (`PRICEPULSE_ENABLE_SCHEDULER=true`).

---

## API Overview

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Service health check and version |
| `GET` | `/api/products` | Search, filter, sort, and paginate tracked products |
| `GET` | `/api/products/categories` | List distinct product categories |
| `POST` | `/api/products/track` | Track a product URL (Amazon, Flipkart, Myntra, generic) + optional target alert |
| `POST` | `/api/products/{id}/refresh` | Re-scrape the live price for a single tracked link |
| `DELETE` | `/api/products/{id}` | Remove a tracked product and its history |
| `POST` | `/api/scrape/refresh-links` | Refresh all user-tracked product URLs in one run |
| `GET` | `/api/products/export?format=csv` | Stream catalog as CSV or JSON |
| `GET` | `/api/products/{id}` | Product details + historical price series + Buy/Wait advice |
| `GET` | `/api/products/{id}/recommendation?days=365` | 1-year price stats and Buy Now vs. Wait score |
| `POST` | `/api/products/{id}/history/import` | Import historical `(date, price)` CSV rows |
| `POST` | `/api/products/{id}/simulate-year` | Generate clearly labeled 1Y demo preview history |
| `GET` | `/api/products/{id}/history` | Time-series price snapshots |
| `GET` | `/api/analytics/summary` | Dashboard KPI summary |
| `GET` | `/api/analytics/categories` | Per-category average/min/max stats |
| `GET` | `/api/analytics/price-drops` | Largest recent percentage drops |
| `GET/POST` | `/api/alerts/rules` | List or create price alert rules |
| `PATCH/DELETE` | `/api/alerts/rules/{id}` | Update or delete an alert rule |
| `GET` | `/api/alerts/events` | View triggered alert events |
| `POST` | `/api/alerts/events/read-all` | Mark all unread alerts as read |
| `POST` | `/api/scrape/run` | Queue a background Playwright scrape |
| `POST` | `/api/scrape/seed` | Seed realistic demo price history |
| `GET` | `/api/scrape/runs` | View scrape execution history & metrics |

---

## Testing & Linting

```bash
ruff check src tests
ruff format --check src tests
pytest -v
```

---

## Resume Bullet Points (Ready to Customize)

- **Built PricePulse**, an automated e-commerce price & trend tracker using **Python, Playwright, FastAPI, and SQLite (WAL mode)**, supporting paginated scraping, `robots.txt` compliance, exponential-backoff retries, and resource blocking for faster headless Chromium runs.
- **Designed a normalized time-series database schema** tracking product snapshots, stock status, and historical min/max prices alongside a configurable alert engine (`target_price` and `percent_drop` rules) with webhook notifications.
- **Developed a RESTful FastAPI service and interactive dashboard** featuring filtered search, SVG price-history visualizations, category analytics, background scrape execution, and streaming CSV/JSON exports.
- **Automated daily scraping and quality gates with GitHub Actions & Docker**, including scheduled cron scrapes with SQLite cache persistence, artifact exports, Ruff linting, and a pytest unit/integration test suite across Python 3.10–3.12.

---

## Project Structure

```text
├── .github/workflows/
│   ├── ci.yml                  # Ruff + pytest across Python 3.10–3.12
│   └── scheduled_scrape.yml    # Daily automated Playwright scrape + CSV artifact
├── config/targets.yaml         # Declarative target sites & pagination limits
├── src/pricepulse/
│   ├── api/                    # FastAPI app, dependencies, and REST routers
│   ├── scraper/                # Base scraper, Playwright browser, Books adapter, runner
│   ├── alerts.py               # Rule evaluator & webhook dispatcher
│   ├── cli.py                  # pricepulse CLI (scrape, seed, export, serve, schedule)
│   ├── config.py               # Pydantic settings & YAML target loader
│   ├── db.py                   # Parameterized SQLite WAL repository
│   ├── demo_seed.py            # Offline multi-day price history generator
│   ├── models.py               # Pydantic v2 schemas & ScrapedProduct dataclass
│   └── scheduler.py            # APScheduler periodic job setup
├── static/index.html           # Zero-dependency interactive dashboard
├── tests/                      # Parser unit tests, DB/alert tests, API integration tests
├── Dockerfile
└── docker-compose.yml
```

## License

MIT
