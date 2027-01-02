"""TASKS.md #93 (BUILD_PLAN.md Phase 7): every env var this app reads
goes through app/settings.py's Settings model instead of scattered
os.environ calls."""

import pytest
from pydantic import ValidationError

from app.settings import Settings


def test_database_url_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/db")
    settings = Settings()
    assert settings.database_url == "postgresql://example/db"


def test_database_url_is_required(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()


def test_defaults_when_only_database_url_is_set(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/db")
    monkeypatch.delenv("MATCHER_MODE", raising=False)
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    settings = Settings()
    assert settings.matcher_mode == "embedded"
    assert settings.allowed_origins == ""
    assert settings.log_level == "INFO"


def test_each_field_reads_its_own_env_var(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/db")
    monkeypatch.setenv("MATCHER_MODE", "external")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://example.com")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    settings = Settings()
    assert settings.matcher_mode == "external"
    assert settings.allowed_origins == "https://example.com"
    assert settings.log_level == "DEBUG"
