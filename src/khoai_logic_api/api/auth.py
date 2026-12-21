"""Optional client authentication hook for job endpoints."""

from hmac import compare_digest

from fastapi import Header, HTTPException

from khoai_logic_api.config import get_settings


def require_client_auth(authorization: str | None = Header(default=None)) -> None:
    """Require a bearer token when CLIENT_API_KEY is configured."""

    expected = get_settings().client_api_key
    if not expected:
        return
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized", headers={"WWW-Authenticate": "Bearer"})
