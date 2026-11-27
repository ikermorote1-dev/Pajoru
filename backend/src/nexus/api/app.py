"""FastAPI application factory."""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from nexus import __version__
from nexus.api.deps import UNSAFE_METHODS, rate_limit
from nexus.config import Settings, get_settings
from nexus.control.telemetry import Metrics, TelemetryRecorder
from nexus.core.errors import NexusError, RateLimited
from nexus.core.logging import configure_logging, request_id_var
from nexus.core.security import ip_fingerprint
from nexus.services import Services

log = logging.getLogger(__name__)
API_PREFIX = "/api/v1"

DESCRIPTION = """
**NEXUS Ω** — open-source research platform for perpetual-futures markets.

Every analytical response is an *epistemic result*: a value together with its status
(`observed`, `calculated`, `estimated`, `hypothesis`, `simulated`, `unknown`), the method,
its parameters, the SHA-256 snapshots of the input data, assumptions and limitations.

Authentication: `Authorization: Bearer nxk_…` (API key) or a browser session cookie with
the `X-CSRF-Token` header on unsafe methods. Heavy work is asynchronous (`202` + job id).
"""


def _error(
    status: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or {},
                "request_id": request_id_var.get(),
            }
        },
        headers=headers,
    )


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or (services.settings if services else get_settings())
    configure_logging(settings.log_level, settings.log_json)
    owns_services = services is None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        svc = services or Services.create(settings)
        app.state.services = svc
        app.state.telemetry = TelemetryRecorder(svc.db)
        app.state.telemetry.start()
        if settings.embedded_worker:
            svc.start_embedded_worker()
        log.info("nexus api started", extra={"version": __version__, "dialect": svc.db.dialect})
        try:
            yield
        finally:
            app.state.telemetry.stop()
            if owns_services:
                svc.close()
            else:
                svc.stop_embedded_worker()

    app = FastAPI(
        title="NEXUS Ω API",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=f"{API_PREFIX}/redoc",
        dependencies=[Depends(rate_limit)],
    )
    app.state.metrics = Metrics()
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-CSRF-Token", "X-Request-ID"],
        )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rid = request.headers.get("x-request-id") or secrets.token_hex(8)
        rid = rid[:64]
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            duration = time.perf_counter() - started
            route = request.scope.get("route")
            template = getattr(route, "path", None) or "unmatched"
            # FastAPI includes routers lazily: route.path lacks the include prefix.
            if request.url.path.startswith(API_PREFIX) and not template.startswith(API_PREFIX) and route:
                template = API_PREFIX + template
            metrics: Metrics = request.app.state.metrics
            metrics.requests.labels(request.method, template, str(status)).inc()
            metrics.latency.labels(request.method, template).observe(duration)
            principal = getattr(request.state, "principal", None)
            telemetry: TelemetryRecorder | None = getattr(request.app.state, "telemetry", None)
            if telemetry is not None and template.startswith(API_PREFIX):
                telemetry.usage(
                    {
                        "ts": int(time.time() * 1000),
                        "principal_id": getattr(principal, "user_id", None),
                        "api_key_id": getattr(principal, "api_key_id", None),
                        "method": request.method,
                        "route": template[:300],
                        "status_code": status,
                        "duration_ms": round(duration * 1000, 3),
                    }
                )
                if request.method in UNSAFE_METHODS:
                    secret = request.app.state.services.settings.secret
                    telemetry.audit(
                        {
                            "ts": int(time.time() * 1000),
                            "principal_id": getattr(principal, "user_id", None),
                            "principal_type": getattr(principal, "kind", "anonymous"),
                            "action": f"{request.method} {template}"[:120],
                            "method": request.method,
                            "path": request.url.path[:400],
                            "status_code": status,
                            "request_id": rid,
                            "ip_hash": ip_fingerprint(
                                request.client.host if request.client else None, secret
                            ),
                            "details": {"api_key_id": getattr(principal, "api_key_id", None)},
                        }
                    )
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = rid
        decision = getattr(request.state, "rate_limit", None)
        if decision is not None:
            response.headers["X-RateLimit-Limit"] = str(decision.capacity)
            response.headers["X-RateLimit-Remaining"] = str(int(decision.remaining))
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(NexusError)
    async def nexus_error(request: Request, exc: NexusError) -> JSONResponse:
        headers = None
        if isinstance(exc, RateLimited):
            headers = {"Retry-After": str(max(1, int(exc.retry_after_s + 0.999)))}
        return _error(exc.http_status, exc.code, exc.message, exc.details, headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()
        ]
        return _error(422, "validation_failed", "request validation failed", {"errors": errors})

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        services_: Services | None = getattr(request.app.state, "services", None)
        fp = None
        if services_ is not None:
            fp = services_.errors.capture(exc, context={"path": request.url.path, "method": request.method})
        return _error(500, "internal_error", "internal server error", {"fingerprint": fp})

    from nexus.api.routes import auth, data, dna, jobs, meta

    for module in (meta, auth, data, dna, jobs):
        app.include_router(module.router, prefix=API_PREFIX)
    _include_optional_routers(app)
    return app


def _include_optional_routers(app: FastAPI) -> None:
    """Routers of systems that are added stage by stage."""
    import importlib

    for name in (
        "risk",
        "events",
        "quant",
        "twin",
        "timemachine",
        "butterfly",
        "investigator",
        "memory",
        "control",
        "network",
    ):
        try:
            module = importlib.import_module(f"nexus.api.routes.{name}")
        except ModuleNotFoundError as exc:
            if exc.name != f"nexus.api.routes.{name}":
                raise
            continue
        app.include_router(module.router, prefix=API_PREFIX)
