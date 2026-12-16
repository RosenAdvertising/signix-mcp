"""Configuration and startup failure tests."""

from __future__ import annotations

from signix_mcp.config import ConfigError, SignixConfig
from signix_mcp.server import main


def test_missing_credentials_names_every_variable() -> None:
    try:
        SignixConfig.from_env({})
    except ConfigError as exc:
        message = str(exc)
    else:
        raise AssertionError("expected ConfigError")

    assert "SIGNIX_SPONSOR" in message
    assert "SIGNIX_CLIENT" in message
    assert "SIGNIX_USER_ID" in message
    assert "SIGNIX_PASSWORD" in message


def test_startup_missing_credentials_is_clean(monkeypatch, capsys) -> None:
    for name in (
        "SIGNIX_SPONSOR",
        "SIGNIX_CLIENT",
        "SIGNIX_USER_ID",
        "SIGNIX_PASSWORD",
        "SIGNIX_ENVIRONMENT",
    ):
        monkeypatch.delenv(name, raising=False)

    assert main() == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "SIGNiX MCP configuration error" in captured.err
    assert "Traceback" not in captured.err


def test_environment_selects_only_official_urls() -> None:
    base = {
        "SIGNIX_SPONSOR": "s",
        "SIGNIX_CLIENT": "c",
        "SIGNIX_USER_ID": "u",
        "SIGNIX_PASSWORD": "p",
    }
    test = SignixConfig.from_env({**base, "SIGNIX_ENVIRONMENT": "test"})
    production = SignixConfig.from_env({**base, "SIGNIX_ENVIRONMENT": "production"})

    assert test.base_url == SignixConfig.TEST_URL
    assert production.base_url == SignixConfig.PRODUCTION_URL
