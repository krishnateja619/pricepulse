"""FastAPI dependency providers."""

from __future__ import annotations

from pricepulse.config import Settings, get_settings
from pricepulse.db import Database


def get_app_settings() -> Settings:
    """Return application settings."""
    return get_settings()


def get_db() -> Database:
    """Return a Database repository bound to the configured SQLite path."""
    settings = get_settings()
    return Database(settings.db_path)
