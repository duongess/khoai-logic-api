"""Authenticate internal runner callbacks."""

import logging
from hmac import compare_digest

from fastapi import Header, HTTPException

from khoai_logic_api.config import get_settings

logger = logging.getLogger(__name__)


def require_runner_auth(x_api_key: str | None = Header(default=None)) -> None:
    """Accept internal callbacks only with the configured runner key."""

    expected = get_settings().runner_api_key
    if not expected or not x_api_key or not compare_digest(x_api_key, expected):
        logger.warning("Runner callback authorization failed")
        raise HTTPException(status_code=401, detail="Unauthorized")
