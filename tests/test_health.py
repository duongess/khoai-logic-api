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
    assert response.json() == {"status": "ok"}
