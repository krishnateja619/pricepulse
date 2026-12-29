"""SQLite persistence layer with WAL mode, indexes, and typed repositories."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pricepulse.models import ScrapedProduct


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'GBP',
    image_url TEXT,
    rating INTEGER,
    availability TEXT NOT NULL DEFAULT 'In stock',
    in_stock INTEGER NOT NULL DEFAULT 1,
    current_price REAL NOT NULL,
    previous_price REAL,
    min_price REAL NOT NULL,
    max_price REAL NOT NULL,
    last_scraped_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    products_found INTEGER NOT NULL DEFAULT 0,
    snapshots_saved INTEGER NOT NULL DEFAULT 0,
    alerts_triggered INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_seconds REAL
);

CREATE TABLE IF NOT EXISTS price_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    price REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'GBP',
    in_stock INTEGER NOT NULL DEFAULT 1,
    availability TEXT NOT NULL DEFAULT 'In stock',
    rating INTEGER,
    scraped_at TEXT NOT NULL,
    scrape_run_id INTEGER,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
    FOREIGN KEY (scrape_run_id) REFERENCES scrape_runs(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS alert_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER,
    rule_type TEXT NOT NULL CHECK (rule_type IN ('target_price', 'percent_drop')),
    threshold_value REAL NOT NULL CHECK (threshold_value > 0),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER,
    product_id INTEGER NOT NULL,
    old_price REAL,
    new_price REAL NOT NULL,
    drop_percent REAL,
    message TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    triggered_at TEXT NOT NULL,
    FOREIGN KEY (rule_id) REFERENCES alert_rules(id) ON DELETE SET NULL,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);
CREATE INDEX IF NOT EXISTS idx_products_source ON products(source);
CREATE INDEX IF NOT EXISTS idx_snapshots_product_time
    ON price_snapshots(product_id, scraped_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_events_triggered
    ON alert_events(triggered_at DESC);
CREATE INDEX IF NOT EXISTS idx_scrape_runs_started
    ON scrape_runs(started_at DESC);
"""


def _row_to_product(row: sqlite3.Row) -> dict[str, Any]:
    current_price = float(row["current_price"])
    previous_price = float(row["previous_price"]) if row["previous_price"] is not None else None
    change_amount: float | None = None
    change_percent: float | None = None
    if previous_price is not None and previous_price > 0:
        change_amount = round(current_price - previous_price, 2)
        change_percent = round(((current_price - previous_price) / previous_price) * 100.0, 2)

    return {
        "id": row["id"],
        "external_id": row["external_id"],
        "source": row["source"],
        "title": row["title"],
        "url": row["url"],
        "category": row["category"],
        "currency": row["currency"],
        "image_url": row["image_url"],
        "rating": row["rating"],
        "availability": row["availability"],
        "in_stock": bool(row["in_stock"]),
        "current_price": round(current_price, 2),
        "previous_price": round(previous_price, 2) if previous_price is not None else None,
        "min_price": round(float(row["min_price"]), 2),
        "max_price": round(float(row["max_price"]), 2),
        "change_amount": change_amount,
        "change_percent": change_percent,
        "last_scraped_at": row["last_scraped_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class Database:
    """Thread-safe SQLite repository wrapper."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create tables and indexes if they do not exist."""
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # ------------------------------------------------------------------
    # Scrape runs
    # ------------------------------------------------------------------
    def create_scrape_run(self, source: str, started_at: str | None = None) -> int:
        ts = started_at or utc_now_iso()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO scrape_runs (source, status, started_at)
                VALUES (?, 'running', ?)
                """,
                (source, ts),
            )
            return int(cursor.lastrowid)

    def finish_scrape_run(
        self,
        run_id: int,
        status: str,
        products_found: int,
        snapshots_saved: int,
        alerts_triggered: int,
        duration_seconds: float,
        error_message: str | None = None,
        finished_at: str | None = None,
    ) -> None:
        ts = finished_at or utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE scrape_runs
                SET status = ?,
                    products_found = ?,
                    snapshots_saved = ?,
                    alerts_triggered = ?,
                    error_message = ?,
                    finished_at = ?,
                    duration_seconds = ?
                WHERE id = ?
                """,
                (
                    status,
                    products_found,
                    snapshots_saved,
                    alerts_triggered,
                    error_message,
                    ts,
                    round(duration_seconds, 2),
                    run_id,
                ),
            )

    def list_scrape_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scrape_runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Products & price snapshots
    # ------------------------------------------------------------------
    def upsert_product_and_snapshot(
        self,
        item: ScrapedProduct,
        scraped_at: str | None = None,
        scrape_run_id: int | None = None,
    ) -> tuple[int, float | None, float]:
        """Insert or update a product and append a historical price snapshot.

        Returns (product_id, old_price_or_none, new_price).
        """
        ts = scraped_at or utc_now_iso()
        price = round(float(item.price), 2)
        in_stock_int = 1 if item.in_stock else 0

        with self.connect() as conn:
            existing = conn.execute(
                """
                SELECT id, current_price, previous_price, min_price, max_price
                FROM products
                WHERE url = ?
                """,
                (item.url,),
            ).fetchone()

            if existing is None:
                cursor = conn.execute(
                    """
                    INSERT INTO products (
                        external_id, source, title, url, category, currency,
                        image_url, rating, availability, in_stock,
                        current_price, previous_price, min_price, max_price,
                        last_scraped_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.external_id,
                        item.source,
                        item.title,
                        item.url,
                        item.category,
                        item.currency,
                        item.image_url,
                        item.rating,
                        item.availability,
                        in_stock_int,
                        price,
                        price,
                        price,
                        ts,
                        ts,
                        ts,
                    ),
                )
                product_id = int(cursor.lastrowid)
                old_price: float | None = None
            else:
                product_id = int(existing["id"])
                stored_current = round(float(existing["current_price"]), 2)
                stored_prev = (
                    round(float(existing["previous_price"]), 2)
                    if existing["previous_price"] is not None
                    else None
                )
                # Track the last distinct price so unchanged re-scrapes don't erase a drop.
                new_prev = stored_current if price != stored_current else stored_prev
                old_price = stored_current
                new_min = min(round(float(existing["min_price"]), 2), price)
                new_max = max(round(float(existing["max_price"]), 2), price)

                conn.execute(
                    """
                    UPDATE products
                    SET title = ?,
                        category = ?,
                        currency = ?,
                        image_url = COALESCE(?, image_url),
                        rating = ?,
                        availability = ?,
                        in_stock = ?,
                        current_price = ?,
                        previous_price = ?,
                        min_price = ?,
                        max_price = ?,
                        last_scraped_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        item.title,
                        item.category,
                        item.currency,
                        item.image_url,
                        item.rating,
                        item.availability,
                        in_stock_int,
                        price,
                        new_prev,
                        new_min,
                        new_max,
                        ts,
                        ts,
                        product_id,
                    ),
                )

            conn.execute(
                """
                INSERT INTO price_snapshots (
                    product_id, price, currency, in_stock, availability,
                    rating, scraped_at, scrape_run_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    product_id,
                    price,
                    item.currency,
                    in_stock_int,
                    item.availability,
                    item.rating,
                    ts,
                    scrape_run_id,
                ),
            )

        return product_id, old_price, price

    def list_products(
        self,
        search: str | None = None,
        category: str | None = None,
        in_stock_only: bool = False,
        sort_by: str = "updated_at",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []

        if search:
            clauses.append("title LIKE ?")
            params.append(f"%{search.strip()}%")
        if category:
            clauses.append("LOWER(category) = LOWER(?)")
            params.append(category.strip())
        if in_stock_only:
            clauses.append("in_stock = 1")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        sort_map = {
            "title": "title",
            "price": "current_price",
            "rating": "rating",
            "category": "category",
            "updated_at": "last_scraped_at",
            "drop": (
                "CASE WHEN previous_price IS NOT NULL AND previous_price > 0 "
                "THEN (current_price - previous_price) / previous_price ELSE 0 END"
            ),
        }
        order_expr = sort_map.get(sort_by, "last_scraped_at")
        direction = "ASC" if sort_dir.lower() == "asc" else "DESC"

        with self.connect() as conn:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM products {where_sql}",
                    params,
                ).fetchone()[0]
            )
            rows = conn.execute(
                f"""
                SELECT * FROM products
                {where_sql}
                ORDER BY {order_expr} {direction}, id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

        return [_row_to_product(r) for r in rows], total

    def get_product(self, product_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            return _row_to_product(row) if row else None

    def get_product_history(self, product_id: int, limit: int = 400) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, product_id, price, currency, in_stock,
                       availability, rating, scraped_at, scrape_run_id
                FROM price_snapshots
                WHERE product_id = ?
                ORDER BY scraped_at ASC, id ASC
                LIMIT ?
                """,
                (product_id, limit),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "product_id": r["product_id"],
                    "price": round(float(r["price"]), 2),
                    "currency": r["currency"],
                    "in_stock": bool(r["in_stock"]),
                    "availability": r["availability"],
                    "rating": r["rating"],
                    "scraped_at": r["scraped_at"],
                    "scrape_run_id": r["scrape_run_id"],
                }
                for r in rows
            ]

    def bulk_insert_snapshots(
        self,
        product_id: int,
        entries: list[tuple[str, float]],
        currency: str,
        availability: str = "Historical import",
        in_stock: bool = True,
        rating: int | None = None,
    ) -> int:
        """Insert many historical (iso_timestamp, price) snapshots in a single transaction."""
        if not entries:
            return 0
        in_stock_int = 1 if in_stock else 0
        rows = [
            (
                product_id,
                round(float(price), 2),
                currency,
                in_stock_int,
                availability,
                rating,
                ts,
                None,
            )
            for ts, price in entries
        ]
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO price_snapshots (
                    product_id, price, currency, in_stock, availability,
                    rating, scraped_at, scrape_run_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            stats = conn.execute(
                """
                SELECT MIN(price) AS min_p, MAX(price) AS max_p
                FROM price_snapshots
                WHERE product_id = ?
                """,
                (product_id,),
            ).fetchone()
            # Keep previous_price from the second-most-recent distinct observation.
            latest_rows = conn.execute(
                """
                SELECT price FROM price_snapshots
                WHERE product_id = ?
                ORDER BY scraped_at DESC, id DESC
                LIMIT 60
                """,
                (product_id,),
            ).fetchall()
            cur_row = conn.execute(
                "SELECT current_price FROM products WHERE id = ?",
                (product_id,),
            ).fetchone()
            prev_distinct: float | None = None
            if cur_row is not None:
                cur_val = round(float(cur_row["current_price"]), 2)
                for lr in latest_rows:
                    cand = round(float(lr["price"]), 2)
                    if cand != cur_val:
                        prev_distinct = cand
                        break
            conn.execute(
                """
                UPDATE products
                SET min_price = ?,
                    max_price = ?,
                    previous_price = COALESCE(?, previous_price),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    round(float(stats["min_p"]), 2),
                    round(float(stats["max_p"]), 2),
                    prev_distinct,
                    utc_now_iso(),
                    product_id,
                ),
            )
        return len(rows)

    def delete_product(self, product_id: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
            return cursor.rowcount > 0

    def list_tracked_link_products(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM products
                WHERE source IN ('amazon', 'flipkart', 'myntra', 'generic')
                ORDER BY id DESC
                """
            ).fetchall()
            return [_row_to_product(r) for r in rows]

    def list_categories(self) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT category FROM products ORDER BY category ASC"
            ).fetchall()
            return [str(r["category"]) for r in rows]

    # ------------------------------------------------------------------
    # Alert rules & events
    # ------------------------------------------------------------------
    def create_alert_rule(
        self,
        rule_type: str,
        threshold_value: float,
        product_id: int | None = None,
        active: bool = True,
    ) -> dict[str, Any]:
        ts = utc_now_iso()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO alert_rules (product_id, rule_type, threshold_value, active, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (product_id, rule_type, round(float(threshold_value), 2), 1 if active else 0, ts),
            )
            rule_id = int(cursor.lastrowid)
        return self.get_alert_rule(rule_id)  # type: ignore[return-value]

    def get_alert_rule(self, rule_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT r.*, p.title AS product_title
                FROM alert_rules r
                LEFT JOIN products p ON p.id = r.product_id
                WHERE r.id = ?
                """,
                (rule_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "id": row["id"],
                "product_id": row["product_id"],
                "product_title": row["product_title"],
                "rule_type": row["rule_type"],
                "threshold_value": float(row["threshold_value"]),
                "active": bool(row["active"]),
                "created_at": row["created_at"],
            }

    def list_alert_rules(self, active_only: bool = False) -> list[dict[str, Any]]:
        where_sql = "WHERE r.active = 1" if active_only else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT r.*, p.title AS product_title
                FROM alert_rules r
                LEFT JOIN products p ON p.id = r.product_id
                {where_sql}
                ORDER BY r.id DESC
                """
            ).fetchall()
            return [
                {
                    "id": row["id"],
                    "product_id": row["product_id"],
                    "product_title": row["product_title"],
                    "rule_type": row["rule_type"],
                    "threshold_value": float(row["threshold_value"]),
                    "active": bool(row["active"]),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]

    def update_alert_rule(
        self,
        rule_id: int,
        threshold_value: float | None = None,
        active: bool | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_alert_rule(rule_id)
        if not existing:
            return None
        new_threshold = (
            round(float(threshold_value), 2)
            if threshold_value is not None
            else existing["threshold_value"]
        )
        new_active = 1 if (existing["active"] if active is None else active) else 0
        with self.connect() as conn:
            conn.execute(
                "UPDATE alert_rules SET threshold_value = ?, active = ? WHERE id = ?",
                (new_threshold, new_active, rule_id),
            )
        return self.get_alert_rule(rule_id)

    def delete_alert_rule(self, rule_id: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute("DELETE FROM alert_rules WHERE id = ?", (rule_id,))
            return cursor.rowcount > 0

    def get_applicable_rules(self, product_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM alert_rules
                WHERE active = 1 AND (product_id = ? OR product_id IS NULL)
                """,
                (product_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_alert_event(
        self,
        rule_id: int | None,
        product_id: int,
        old_price: float | None,
        new_price: float,
        drop_percent: float | None,
        message: str,
        triggered_at: str | None = None,
    ) -> int:
        ts = triggered_at or utc_now_iso()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO alert_events (
                    rule_id, product_id, old_price, new_price,
                    drop_percent, message, is_read, triggered_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    rule_id,
                    product_id,
                    round(old_price, 2) if old_price is not None else None,
                    round(new_price, 2),
                    round(drop_percent, 2) if drop_percent is not None else None,
                    message,
                    ts,
                ),
            )
            return int(cursor.lastrowid)

    def list_alert_events(self, unread_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        where_sql = "WHERE e.is_read = 0" if unread_only else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT e.*, p.title AS product_title, p.category, p.currency
                FROM alert_events e
                JOIN products p ON p.id = e.product_id
                {where_sql}
                ORDER BY e.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "rule_id": r["rule_id"],
                    "product_id": r["product_id"],
                    "product_title": r["product_title"],
                    "category": r["category"],
                    "currency": r["currency"],
                    "old_price": round(float(r["old_price"]), 2)
                    if r["old_price"] is not None
                    else None,
                    "new_price": round(float(r["new_price"]), 2),
                    "drop_percent": round(float(r["drop_percent"]), 2)
                    if r["drop_percent"] is not None
                    else None,
                    "message": r["message"],
                    "is_read": bool(r["is_read"]),
                    "triggered_at": r["triggered_at"],
                }
                for r in rows
            ]

    def mark_alert_read(self, event_id: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE alert_events SET is_read = 1 WHERE id = ?",
                (event_id,),
            )
            return cursor.rowcount > 0

    def mark_all_alerts_read(self) -> int:
        with self.connect() as conn:
            cursor = conn.execute("UPDATE alert_events SET is_read = 1 WHERE is_read = 0")
            return cursor.rowcount

    # ------------------------------------------------------------------
    # Analytics
    # ------------------------------------------------------------------
    def get_analytics_summary(self) -> dict[str, Any]:
        fx_to_inr = {"INR": 1.0, "GBP": 108.0, "USD": 84.0, "EUR": 91.0}
        with self.connect() as conn:
            prod_stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_products,
                    COALESCE(SUM(CASE WHEN in_stock = 1 THEN 1 ELSE 0 END), 0) AS in_stock,
                    COALESCE(SUM(
                        CASE WHEN previous_price IS NOT NULL AND current_price < previous_price
                        THEN 1 ELSE 0 END
                    ), 0) AS price_drops
                FROM products
                """
            ).fetchone()
            price_rows = conn.execute("SELECT current_price, currency FROM products").fetchall()
            inr_prices = [
                float(r["current_price"]) * fx_to_inr.get(str(r["currency"]).upper(), 1.0)
                for r in price_rows
            ]
            avg_inr = (sum(inr_prices) / len(inr_prices)) if inr_prices else 0.0
            total_snapshots = int(
                conn.execute("SELECT COUNT(*) FROM price_snapshots").fetchone()[0]
            )
            unread_alerts = int(
                conn.execute("SELECT COUNT(*) FROM alert_events WHERE is_read = 0").fetchone()[0]
            )
            active_rules = int(
                conn.execute("SELECT COUNT(*) FROM alert_rules WHERE active = 1").fetchone()[0]
            )
            last_run = conn.execute(
                "SELECT started_at, status FROM scrape_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()

        return {
            "total_products": int(prod_stats["total_products"]),
            "in_stock_products": int(prod_stats["in_stock"]),
            "total_snapshots": total_snapshots,
            "price_drops_count": int(prod_stats["price_drops"]),
            "unread_alerts": unread_alerts,
            "active_rules": active_rules,
            "avg_price": round(avg_inr, 2),
            "last_scrape_at": last_run["started_at"] if last_run else None,
            "last_scrape_status": last_run["status"] if last_run else None,
        }

    def get_category_stats(self) -> list[dict[str, Any]]:
        fx_to_inr = {"INR": 1.0, "GBP": 108.0, "USD": 84.0, "EUR": 91.0}
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT category, in_stock, current_price, currency, rating
                FROM products
                ORDER BY category ASC
                """
            ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for r in rows:
            cat = str(r["category"])
            rate = fx_to_inr.get(str(r["currency"]).upper(), 1.0)
            price_inr = float(r["current_price"]) * rate
            bucket = grouped.setdefault(
                cat,
                {
                    "category": cat,
                    "product_count": 0,
                    "in_stock_count": 0,
                    "prices": [],
                    "ratings": [],
                },
            )
            bucket["product_count"] += 1
            if r["in_stock"]:
                bucket["in_stock_count"] += 1
            bucket["prices"].append(price_inr)
            if r["rating"] is not None:
                bucket["ratings"].append(float(r["rating"]))

        result = [
            {
                "category": b["category"],
                "product_count": b["product_count"],
                "in_stock_count": b["in_stock_count"],
                "avg_price": round(sum(b["prices"]) / len(b["prices"]), 2),
                "min_price": round(min(b["prices"]), 2),
                "max_price": round(max(b["prices"]), 2),
                "avg_rating": round(sum(b["ratings"]) / len(b["ratings"]), 2)
                if b["ratings"]
                else None,
            }
            for b in grouped.values()
        ]
        result.sort(key=lambda x: (-x["product_count"], x["category"]))
        return result

    def get_top_price_drops(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM products
                WHERE previous_price IS NOT NULL
                  AND previous_price > 0
                  AND current_price < previous_price
                ORDER BY ((current_price - previous_price) / previous_price) ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [_row_to_product(r) for r in rows]
