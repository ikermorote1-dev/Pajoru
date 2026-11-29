"""FastAPI dependencies: services, DB sessions, principal resolution, scopes, rate limits."""

from __future__ import annotations

import hmac
from collections.abc import Callable, Iterator
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from nexus.control.users import ANONYMOUS, Principal, principal_from_api_key, principal_from_session
from nexus.core.errors import AuthenticationRequired, PermissionDenied, RateLimited
from nexus.core.security import API_KEY_PREFIX, Scope
from nexus.services import Services

SESSION_COOKIE = "nexus_session"
CSRF_COOKIE = "nexus_csrf"
CSRF_HEADER = "x-csrf-token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_services(conn: HTTPConnection) -> Services:
    services: Services = conn.app.state.services
    return services


def get_session(services: Annotated[Services, Depends(get_services)]) -> Iterator[Session]:
    with services.db.session() as s:
        yield s


def _extract_api_key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token.startswith(API_KEY_PREFIX):
            return token
    key = request.headers.get("x-api-key")
    return key.strip() if key else None


def resolve_principal(request: Request, services: Services) -> Principal:
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    principal: Principal | None = None
    key = _extract_api_key(request)
    with services.db.session() as s:
        if key is not None:
            principal = principal_from_api_key(s, key)
            if principal is None:
                raise AuthenticationRequired("invalid or revoked API key")
        else:
            token = request.cookies.get(SESSION_COOKIE)
            if token:
                principal = principal_from_session(s, token)
    if principal is not None and principal.via_cookie and request.method in UNSAFE_METHODS:
        header = request.headers.get(CSRF_HEADER, "")
        cookie = request.cookies.get(CSRF_COOKIE, "")
        if not header or not cookie or not hmac.compare_digest(header, cookie):
            raise PermissionDenied("missing or invalid CSRF token")
    if principal is None:
        principal = (
            Principal(kind="anonymous", scopes=frozenset({Scope.READ})) if services.settings.public_read else ANONYMOUS
        )
    request.state.principal = principal
    return principal


def current_principal(request: Request, services: Annotated[Services, Depends(get_services)]) -> Principal:
    return resolve_principal(request, services)


# Compute-heavy POSTs (Monte Carlo, walk-forward, investigations, network timelines, event studies, ingestion)
# draw 10 tokens from the caller's bucket; anonymous visitors of a public deployment can reach several of them.
HEAVY_POST_SEGMENTS = (
    "/butterfly/",
    "/quant/",
    "/investigations",
    "/network/",
    "/data/ingest",
    "/risk/prop-challenge",
    "/risk/mfp/",
    "/risk/pass-map",
    "/risk/policy",
    "/botlab/",
    "/twin/",
    "/events/study",
)


def _cost(request: Request) -> float:
    path = request.url.path
    if path.endswith("/risk/mfp/copilot"):
        return 3.0  # polled every few seconds; served mostly from cache
    if request.method in UNSAFE_METHODS and any(seg in path for seg in HEAVY_POST_SEGMENTS):
        return 10.0
    return 1.0


def rate_limit(conn: HTTPConnection, services: Annotated[Services, Depends(get_services)]) -> None:
    if conn.scope.get("type") != "http":
        return  # WebSockets authenticate on connect and are long-lived; they are not token-bucket limited
    request = cast(Request, conn)
    limiter = services.limiter
    if limiter is None:
        return
    principal = resolve_principal(request, services)
    key = principal.rate_key
    if principal.kind == "anonymous":
        client = request.client.host if request.client else "unknown"
        key = f"ip:{client}"
    decision = limiter.hit(key, _cost(request))
    request.state.rate_limit = decision
    if not decision.allowed:
        raise RateLimited(
            "rate limit exceeded", retry_after_s=decision.retry_after_s, details={"capacity": decision.capacity}
        )


def require(scope: Scope) -> Callable[..., Principal]:
    def dependency(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
        principal.require(scope)
        return principal

    return dependency


ServicesDep = Annotated[Services, Depends(get_services)]
# scope="function": commit before the response is sent, so a 2xx means the writes are durable and a job id
# returned to the client can be polled at once (the default "request" scope commits after the response).
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
ReadPrincipal = Annotated[Principal, Depends(require(Scope.READ))]
ResearchPrincipal = Annotated[Principal, Depends(require(Scope.RESEARCH))]
AdminPrincipal = Annotated[Principal, Depends(require(Scope.ADMIN))]
AnyPrincipal = Annotated[Principal, Depends(current_principal)]
