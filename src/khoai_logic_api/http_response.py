"""Shared HTTP response envelope for service routes."""

import json
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


def api_response(data=None, code: int = 200, messages: str = "Request completed successfully.",
                 headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=code,
        content={"code": code, "status": "success" if 200 <= code < 300 else "error",
                 "messages": messages, "data": jsonable_encoder(data) if 200 <= code < 300 else None},
        headers=headers,
    )


def _message(payload: object, code: int) -> str:
    if code >= 400 and isinstance(payload, dict):
        for field in ("messages", "detail", "error"):
            value = payload.get(field)
            if isinstance(value, str) and value.strip():
                return value
    if code == 202:
        return "Request accepted."
    if 200 <= code < 300:
        return "Request completed successfully."
    try:
        return HTTPStatus(code).phrase + "."
    except ValueError:
        return "Request failed."


def install_response_envelope(app: FastAPI) -> None:
    original_openapi = app.openapi

    def enveloped_openapi():
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = original_openapi()
        for path in schema["paths"].values():
            for operation in path.values():
                if not isinstance(operation, dict):
                    continue
                for status, documented in operation.get("responses", {}).items():
                    if not status.isdigit():
                        continue
                    media = documented.get("content", {}).get("application/json")
                    if media is None:
                        continue
                    code = int(status)
                    success = 200 <= code < 300
                    media["schema"] = {
                        "type": "object",
                        "required": ["code", "status", "messages", "data"],
                        "properties": {
                            "code": {"type": "integer", "enum": [code]},
                            "status": {"type": "string", "enum": ["success" if success else "error"]},
                            "messages": {"type": "string"},
                            "data": media["schema"] if success else {"type": "null"},
                        },
                    }
        app.openapi_schema = schema
        return schema

    app.openapi = enveloped_openapi

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        return api_response(code=exc.status_code, messages=_message({"detail": exc.detail}, exc.status_code),
                            headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return api_response(code=422, messages="Invalid request.")

    @app.exception_handler(Exception)
    async def unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        return api_response(code=500, messages="Internal server error.")

    @app.middleware("http")
    async def wrap_response(request: Request, call_next):
        response = await call_next(request)
        # Keep FastAPI's documentation assets usable.
        if request.url.path in {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}:
            return response
        if response.status_code in {204, 304} or "application/json" not in response.headers.get("content-type", ""):
            return response
        body = b"".join([chunk async for chunk in response.body_iterator])
        payload = json.loads(body) if body else None
        headers = {key: value for key, value in response.headers.items()
                   if key.lower() not in {"content-length", "content-type"}}
        return api_response(data=payload, code=response.status_code,
                            messages=_message(payload, response.status_code), headers=headers)
