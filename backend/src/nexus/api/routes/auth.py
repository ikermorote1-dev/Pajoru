"""Authentication: login/logout, current user, registration, API keys."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus.api.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    AnyPrincipal,
    ResearchPrincipal,
    ServicesDep,
    SessionDep,
)
from nexus.control import users
from nexus.core.errors import AuthenticationRequired, PermissionDenied
from nexus.core.security import ROLE_SCOPES, Role, new_csrf_token
from nexus.db.models import ApiKey, User

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)


class RegisterIn(LoginIn):
    display_name: str | None = Field(default=None, max_length=120)


class MeOut(BaseModel):
    kind: str
    user_id: str | None
    email: str | None
    role: str | None
    scopes: list[str]
    registration_open: bool = False


def _set_session_cookies(response: Response, token: str, csrf: str, *, secure: bool, ttl_hours: int) -> None:
    max_age = ttl_hours * 3600
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age, httponly=True, samesite="lax", secure=secure, path="/")
    response.set_cookie(CSRF_COOKIE, csrf, max_age=max_age, httponly=False, samesite="lax", secure=secure, path="/")


@router.post("/login", summary="Start a browser session (httpOnly cookie + CSRF token)")
def login(body: LoginIn, request: Request, response: Response, services: ServicesDep, s: SessionDep) -> dict[str, Any]:
    user = users.authenticate(s, body.email, body.password)
    token = users.open_session(
        s, user, ttl_hours=services.settings.session_ttl_hours, user_agent=request.headers.get("user-agent")
    )
    csrf = new_csrf_token()
    _set_session_cookies(
        response,
        token,
        csrf,
        secure=services.settings.cookie_secure,
        ttl_hours=services.settings.session_ttl_hours,
    )
    return {"user_id": user.id, "email": user.email, "role": user.role, "csrf_token": csrf}


@router.post("/logout", summary="End the current browser session")
def logout(request: Request, response: Response, s: SessionDep, principal: AnyPrincipal) -> dict[str, bool]:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        users.close_session(s, token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.post("/register", summary="Create a researcher account (when registration is enabled)")
def register(body: RegisterIn, services: ServicesDep, s: SessionDep) -> dict[str, Any]:
    if not services.settings.allow_registration:
        raise PermissionDenied("registration is disabled on this deployment")
    user = users.create_user(s, body.email, body.password, display_name=body.display_name, role=Role.RESEARCHER)
    return {"user_id": user.id, "email": user.email, "role": user.role}


@router.get("/me", response_model=MeOut, summary="The calling principal and its scopes")
def me(principal: AnyPrincipal, services: ServicesDep) -> MeOut:
    return MeOut(
        kind=principal.kind,
        user_id=principal.user_id,
        email=principal.email,
        role=principal.role.value if principal.role else None,
        scopes=sorted(principal.scopes),
        registration_open=services.settings.allow_registration,
    )


# --------------------------------------------------------------------------- API keys
class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["read"])
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


def _key_out(row: ApiKey) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "scopes": row.scopes,
        "created_at": row.created_at,
        "last_used_at": row.last_used_at,
        "expires_at": row.expires_at,
        "revoked_at": row.revoked_at,
    }


@router.get("/keys", summary="List your API keys (secrets are never returned)")
def list_keys(principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    rows = s.scalars(select(ApiKey).where(ApiKey.user_id == principal.user_id).order_by(ApiKey.created_at.desc()))
    return {"items": [_key_out(r) for r in rows]}


@router.post("/keys", summary="Create an API key; the secret is shown once")
def create_key(body: KeyIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    if principal.kind == "api_key":
        raise PermissionDenied("API keys cannot create other API keys; use a browser session")
    if principal.user_id is None:
        raise AuthenticationRequired("user required")
    row, secret = users.create_api_key(s, principal.user_id, body.name, body.scopes, body.expires_in_days)
    return {**_key_out(row), "key": secret, "warning": "Store this key now; it cannot be shown again."}


@router.delete("/keys/{key_id}", summary="Revoke an API key")
def revoke_key(key_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, bool]:
    assert principal.user_id is not None
    users.revoke_api_key(s, principal.user_id, key_id)
    return {"revoked": True}


@router.get("/roles", summary="Role → scope mapping")
def roles() -> dict[str, list[str]]:
    return {r.value: sorted(s.value for s in scopes) for r, scopes in ROLE_SCOPES.items()}


def get_user(s: SessionDep, user_id: str) -> User | None:
    return s.get(User, user_id)
