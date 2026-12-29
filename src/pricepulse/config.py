"""Application settings and declarative target configuration loader."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class TargetConfig(BaseModel):
    """A single scraping target defined in config/targets.yaml."""

    name: str
    adapter: str = "books_toscrape"
    enabled: bool = True
    url: str
    category: str
    max_pages: int = Field(default=1, ge=1, le=50)


class Settings(BaseSettings):
    """Environment-driven application configuration."""

    model_config = SettingsConfigDict(
        env_prefix="PRICEPULSE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "development"
    db_path: Path = Path("data/pricepulse.db")
    targets_path: Path = Path("config/targets.yaml")
    log_level: str = "INFO"

    headless: bool = True
    request_delay_seconds: float = Field(default=0.75, ge=0.0)
    max_retries: int = Field(default=3, ge=1, le=10)
    timeout_ms: int = Field(default=25000, ge=1000)
    respect_robots_txt: bool = True
    user_agent: str = (
        "PricePulseBot/1.0 (+https://github.com/krishnateja619/pricepulse; "
        "educational price tracker)"
    )

    enable_scheduler: bool = False
    scrape_interval_hours: int = Field(default=6, ge=1, le=168)
    alert_webhook_url: str | None = None

    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:8000", "http://127.0.0.1:8000"]
    )


def load_targets(targets_path: Path) -> list[TargetConfig]:
    """Load and validate scraping targets from a YAML file."""
    if not targets_path.exists():
        return []
    raw = yaml.safe_load(targets_path.read_text(encoding="utf-8")) or {}
    items = raw.get("targets", [])
    return [TargetConfig.model_validate(item) for item in items]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
