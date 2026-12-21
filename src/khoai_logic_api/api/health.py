"""Public liveness route."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/v1")


@router.get("/health")
async def health() -> dict[str, str]:
    """Report that the HTTP process is serving requests."""

    return {"status": "ok"}
