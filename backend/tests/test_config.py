"""Pure configuration validation tests (no database or server needed)."""
from __future__ import annotations

import pytest

from app.config import DEFAULT_DEV_JWT_SECRET, Settings


def _settings(**overrides) -> Settings:
    base = {
        "app_env": "production",
        "jwt_secret_key": "a3f1c9d8e7b24f60a1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6",
    }
    base.update(overrides)
    return Settings(**base)


def test_production_accepts_strong_unique_secret():
    _settings().validate_for_startup()


@pytest.mark.parametrize(
    "secret",
    [
        DEFAULT_DEV_JWT_SECRET,
        "replace-with-a-long-random-string-at-least-32-chars",
        "short-secret",
        "please-change-me-before-deploying-this-is-long-enough",
        "REPLACE_WITH_YOUR_OWN_SECRET_VALUE_HERE_1234567890",
        "",
    ],
)
def test_production_rejects_weak_or_placeholder_secret(secret):
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        _settings(jwt_secret_key=secret).validate_for_startup()


def test_development_allows_default_secret():
    Settings(app_env="development", jwt_secret_key=DEFAULT_DEV_JWT_SECRET).validate_for_startup()


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"overs_per_innings": 0}, "OVERS_PER_INNINGS"),
        ({"overs_per_innings": 51}, "OVERS_PER_INNINGS"),
        ({"simulator_interval_seconds": 0.1}, "SIMULATOR_INTERVAL_SECONDS"),
        ({"simulator_interval_seconds": 61}, "SIMULATOR_INTERVAL_SECONDS"),
        ({"admin_password": "short"}, "ADMIN_PASSWORD"),
    ],
)
def test_startup_validation_rejects_invalid_ranges(overrides, expected):
    with pytest.raises(RuntimeError, match=expected):
        _settings(**overrides).validate_for_startup()
