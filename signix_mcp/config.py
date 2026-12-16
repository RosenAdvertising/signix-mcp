"""Environment-only configuration for the SIGNiX FlexAPI client."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar

DEFAULT_RETRIES = 3
DEFAULT_BACKOFF = 0.5


class ConfigError(ValueError):
    """Raised when SIGNiX configuration is missing or invalid."""


@dataclass(frozen=True, slots=True)
class SignixConfig:
    """Validated settings needed to call SIGNiX."""

    TEST_URL: ClassVar[str] = "https://webtest.signix.biz/sdd/b2b/sdddc_ns.jsp"
    PRODUCTION_URL: ClassVar[str] = "https://www.signix.net/sdd/b2b/sdddc_ns.jsp"

    sponsor: str
    client: str
    user_id: str
    password: str = field(repr=False)
    environment: str
    timeout_seconds: float = 90.0
    max_retries: int = DEFAULT_RETRIES
    backoff_seconds: float = DEFAULT_BACKOFF

    @property
    def base_url(self) -> str:
        """Return the fixed official endpoint for the selected environment."""
        if self.environment == "test":
            return self.TEST_URL
        return self.PRODUCTION_URL

    @property
    def is_test(self) -> bool:
        """Return whether requests target SIGNiX webtest."""
        return self.environment == "test"

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> SignixConfig:
        """Load settings from environment variables without fallback credentials."""
        values = os.environ if environ is None else environ
        credential_vars = ("SIGNIX_SPONSOR", "SIGNIX_CLIENT", "SIGNIX_USER_ID", "SIGNIX_PASSWORD")
        missing = [name for name in credential_vars if not values.get(name, "").strip()]
        if missing:
            joined = ", ".join(missing)
            raise ConfigError(
                f"Missing required SIGNiX credential environment variable(s): {joined}. "
                "Copy .env.example, fill in SIGNiX-assigned credentials, and export them."
            )

        environment = values.get("SIGNIX_ENVIRONMENT", "").strip().lower()
        if not environment:
            raise ConfigError(
                "Missing required environment variable SIGNIX_ENVIRONMENT; set it to "
                "'test' or 'production'."
            )
        if environment not in {"test", "production"}:
            raise ConfigError("SIGNIX_ENVIRONMENT must be exactly 'test' or 'production'.")

        timeout_seconds = _positive_float(values, "SIGNIX_TIMEOUT_SECONDS", 90.0)
        max_retries = _bounded_int(
            values, "SIGNIX_MAX_RETRIES", DEFAULT_RETRIES, minimum=0, maximum=8
        )
        backoff_seconds = _positive_float(values, "SIGNIX_BACKOFF_SECONDS", DEFAULT_BACKOFF)

        return cls(
            sponsor=values["SIGNIX_SPONSOR"].strip(),
            client=values["SIGNIX_CLIENT"].strip(),
            user_id=values["SIGNIX_USER_ID"].strip(),
            password=values["SIGNIX_PASSWORD"],
            environment=environment,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
        )


def _positive_float(values: Mapping[str, str], name: str, default: float) -> float:
    raw = values.get(name, str(default))
    try:
        result = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number.") from exc
    if not math.isfinite(result) or result <= 0:
        raise ConfigError(f"{name} must be greater than zero.")
    return result


def _bounded_int(
    values: Mapping[str, str], name: str, default: int, *, minimum: int, maximum: int
) -> int:
    raw = values.get(name, str(default))
    try:
        result = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer.") from exc
    if not minimum <= result <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}.")
    return result
