"""Read service settings from environment variables."""

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True, slots=True)
class Settings:
    """Keep runtime configuration in one validated object."""

    app_env: str
    port: int
    database_url: str
    runner_base_url: str
    runner_api_key: str
    runner_timeout_seconds: float
    client_api_key: str
    require_runner_approval: bool


def _read_bool(name: str, default: bool) -> bool:
    """Reject ambiguous boolean environment values."""

    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in ("true", "1", "yes", "on"):
        return True
    if normalized in ("false", "0", "no", "off"):
        return False
    raise ValueError(f"{name} must be a boolean")


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process without printing secrets."""

    port = int(os.getenv("PORT", "8000"))
    timeout = float(os.getenv("RUNNER_TIMEOUT_SECONDS", "3000"))
    if not 1 <= port <= 65535 or timeout <= 0:
        raise ValueError("PORT and RUNNER_TIMEOUT_SECONDS must be positive valid values")
    return Settings(
        app_env=os.getenv("APP_ENV", "development"),
        port=port,
        database_url=os.getenv("DATABASE_URL", ""),
        runner_base_url=os.getenv("RUNNER_BASE_URL", "http://localhost:5000").rstrip("/"),
        runner_api_key=os.getenv("RUNNER_API_KEY", ""),
        runner_timeout_seconds=timeout,
        client_api_key=os.getenv("CLIENT_API_KEY", ""),
        require_runner_approval=_read_bool("REQUIRE_RUNNER_APPROVAL", True),
    )
