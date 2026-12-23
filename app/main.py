import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import config
from .errors import AppError
from .logging_setup import (
    clean_request_id,
    configure_logging,
    current_request_id,
    log_event,
    request_id_var,
)
from .routes.api import guests as guests_api
from .routes.api import health as health_api
from .routes.api import payments as payments_api
from .routes.api import reports as reports_api
from .routes.api import reservations as reservations_api
from .routes.api import rooms as rooms_api
from .routes.api import tickets as tickets_api
from .routes.pages import dashboard as dashboard_pages
from .routes.pages import reports_pages, reservations_pages, tickets_pages
from .templating import render

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    yield


app = FastAPI(title=config.APP_NAME, version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _wants_json(request: Request) -> bool:
    path = request.url.path
    return path == "/health" or path == "/api" or path.startswith("/api/")


def _error_response(request: Request, status_code: int, code: str, message: str):
    rid = current_request_id(request)
    if _wants_json(request):
        response = JSONResponse(
            status_code=status_code,
            content={"error": {"code": code, "message": message}, "request_id": rid},
        )
    else:
        response = render(
            request,
            "error.html",
            status_code=status_code,
            error_code=code,
            error_message=message,
        )
    if rid:
        response.headers["X-Request-ID"] = rid
    return response


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = clean_request_id(request.headers.get("x-request-id")) or uuid.uuid4().hex
    request.state.request_id = rid
    token = request_id_var.set(rid)
    method = request.method
    path = request.url.path
    started = time.perf_counter()
    log_event("request_start", method=method, path=path)
    status_code = 500
    try:
        if config.is_demo() and method not in ("GET", "HEAD", "OPTIONS"):
            response = _error_response(
                request,
                403,
                "DEMO_READ_ONLY",
                "This demonstration is read-only. Creating, changing or cancelling records is disabled.",
            )
        else:
            response = await call_next(request)
        status_code = response.status_code
    except Exception:
        status_code = 500
        raise
    finally:
        duration_ms = round((time.perf_counter() - started) * 1000)
        log_event(
            "request_end",
            method=method,
            path=path,
            http_status=status_code,
            duration_ms=duration_ms,
        )
        request_id_var.reset(token)
    response.headers["X-Request-ID"] = rid
    return response


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    parts = []
    for error in exc.errors()[:3]:
        loc_parts = []
        for part in error.get("loc", ()):
            if part not in ("body", "query", "path", "header"):
                loc_parts.append(str(part))
        loc = ".".join(loc_parts)
        msg = str(error.get("msg", "Invalid value"))
        parts.append(f"{loc}: {msg}" if loc else msg)
    message = "; ".join(parts) or "Invalid request"
    return _error_response(request, 400, "VALIDATION_ERROR", message)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return _error_response(request, exc.status_code, exc.code, exc.message)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        code, message = "NOT_FOUND", "The requested resource was not found."
    elif exc.status_code == 405:
        code, message = (
            "METHOD_NOT_ALLOWED",
            "This method is not allowed for the requested resource.",
        )
    else:
        code, message = "HTTP_ERROR", str(exc.detail)
    return _error_response(request, exc.status_code, code, message)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    log_event(
        "unhandled_error",
        level="ERROR",
        error_code="INTERNAL_ERROR",
        message=f"Unhandled {type(exc).__name__}",
    )
    return _error_response(
        request,
        500,
        "INTERNAL_ERROR",
        "An unexpected error occurred. Quote the request ID when reporting this problem.",
    )


app.include_router(health_api.router)
app.include_router(rooms_api.router, prefix="/api")
app.include_router(guests_api.router, prefix="/api")
app.include_router(reservations_api.router, prefix="/api")
app.include_router(payments_api.router, prefix="/api")
app.include_router(reports_api.router, prefix="/api")
app.include_router(tickets_api.router, prefix="/api")

app.include_router(dashboard_pages.router)
app.include_router(reservations_pages.router)
app.include_router(tickets_pages.router)
app.include_router(reports_pages.router)
