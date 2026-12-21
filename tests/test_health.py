"""Verify the public liveness endpoint without external services."""

import asyncio

import httpx

from khoai_logic_api.main import create_app


def test_health() -> None:
    """The API can report liveness before database configuration."""

    async def request_health() -> httpx.Response:
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/api/v1/health")

    response = asyncio.run(request_health())
    assert response.status_code == 200
    assert response.json() == {"code": 200, "status": "success",
                               "messages": "Request completed successfully.", "data": {"status": "ok"}}


def test_unhandled_error_has_safe_envelope() -> None:
    app = create_app()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("private detail")

    async def request_error() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/boom")

    response = asyncio.run(request_error())
    assert response.json() == {"code": 500, "status": "error",
                               "messages": "Internal server error.", "data": None}
