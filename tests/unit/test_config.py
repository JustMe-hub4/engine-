"""Tests for application configuration."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def make_settings(**overrides):
    values = {
        "app_env": "production",
        "database_url": "postgresql+psycopg://user:password@localhost/test",
        "api_key_pepper": "a" * 48,
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


def test_production_accepts_strong_pepper():
    settings = make_settings()
    assert settings.app_env == "production"


def test_production_rejects_short_pepper():
    with pytest.raises(ValidationError):
        make_settings(api_key_pepper="short-secret")


def test_production_rejects_example_placeholder():
    with pytest.raises(ValidationError):
        make_settings(api_key_pepper="replace-with-a-strong-random-secret")


def test_invalid_environment_is_rejected():
    with pytest.raises(ValidationError):
        make_settings(app_env="prod")


def test_development_allows_example_pepper():
    settings = make_settings(
        app_env="development",
        api_key_pepper="replace-with-a-strong-random-secret",
    )
    assert settings.app_env == "development"
