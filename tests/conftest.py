"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pricepulse.api.deps import get_db
from pricepulse.api.main import create_app
from pricepulse.db import Database


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Database]:
    """Provide an isolated, initialized SQLite database per test."""
    from pricepulse.config import get_settings

    db_file = tmp_path / "test_pricepulse.db"
    monkeypatch.setenv("PRICEPULSE_DB_PATH", str(db_file))
    monkeypatch.setenv("PRICEPULSE_ENABLE_SCHEDULER", "false")
    get_settings.cache_clear()
    db = Database(db_file)
    db.init_db()
    yield db
    get_settings.cache_clear()


@pytest.fixture()
def client(temp_db: Database) -> Iterator[TestClient]:
    """Provide a FastAPI TestClient wired to the isolated temp SQLite database."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: temp_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
