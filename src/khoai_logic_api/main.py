"""Create the FastAPI application and register versioned routes."""

from fastapi import FastAPI

from khoai_logic_api.api.health import router as health_router
from khoai_logic_api.api.internal import router as internal_router
from khoai_logic_api.api.jobs import router as jobs_router
from khoai_logic_api.config import get_settings
from khoai_logic_api.http_response import install_response_envelope


def create_app() -> FastAPI:
    """Validate basic settings and expose the service API."""

    get_settings()
    app = FastAPI(title="Khoai Logic API", version="0.1.0")
    install_response_envelope(app)
    app.include_router(health_router)
    app.include_router(internal_router)
    app.include_router(jobs_router)
    return app


app = create_app()
