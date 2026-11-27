"""Users, sessions and API keys (System 10 authentication, System 11 permissions)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.errors import AuthenticationRequired, Conflict, NotFound, PermissionDenied, ValidationFailed
from nexus.core.security import (
    ROLE_SCOPES,
    Role,
    Scope,
    hash_password,
    new_api_key,
    new_session_token,
    token_hash,
    verify_password,
)
from nexus.core.timeutil import HOUR_MS, now_ms
from nexus.db.models import ApiKey, AuthSession, User

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


@dataclass(frozen=True)
class Principal:
    kind: str  # user | api_key | anonymous
    user_id: str | None = None
    api_key_id: str | None = None
    role: Role | None = None
    scopes: frozenset[Scope] = field(default_factory=frozenset)
    email: str | None = None
    via_cookie: bool = False

    @property
    def rate_key(self) -> str:
        if self.api_key_id:
            return f"key:{self.api_key_id}"
        if self.user_id:
            return f"user:{self.user_id}"
        return "anon"

    def has(self, scope: Scope) -> bool:
        return scope in self.scopes

    def require(self, scope: Scope) -> None:
        if scope in self.scopes:
            return
        if self.kind == "anonymous":
            raise AuthenticationRequired(f"authentication required ({scope.value} scope)")
        raise PermissionDenied(f"missing scope: {scope.value}", details={"scopes": sorted(self.scopes)})


ANONYMOUS = Principal(kind="anonymous")


def create_user(
    s: Session, email: str, password: str, *, display_name: str | None = None, role: Role = Role.RESEARCHER
) -> User:
    email = email.strip().lower()
    if not EMAIL_RE.fullmatch(email):
        raise ValidationFailed("invalid email address")
    if s.scalar(select(User).where(User.email == email)) is not None:
        raise Conflict("a user with this email already exists")
    try:
        pw = hash_password(password)
    except ValueError as exc:
        raise ValidationFailed(str(exc)) from exc
    user = User(
        email=email, display_name=display_name or email.split("@")[0], password_hash=pw, role=role.value
    )
    s.add(user)
    s.flush()
    return user


def user_count(s: Session) -> int:
    return int(s.scalar(select(func.count()).select_from(User)) or 0)


def authenticate(s: Session, email: str, password: str) -> User:
    user = s.scalar(select(User).where(User.email == email.strip().lower()))
    if (
        not verify_password(password, user.password_hash if user else None)
        or user is None
        or not user.is_active
    ):
        raise AuthenticationRequired("invalid email or password")
    return user


def open_session(s: Session, user: User, *, ttl_hours: int, user_agent: str | None = None) -> str:
    token = new_session_token()
    s.add(
        AuthSession(
            user_id=user.id,
            token_hash=token_hash(token),
            expires_at=now_ms() + ttl_hours * HOUR_MS,
            user_agent=(user_agent or "")[:300],
        )
    )
    s.flush()
    return token


def close_session(s: Session, token: str) -> None:
    row = s.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(token)))
    if row is not None and row.revoked_at is None:
        row.revoked_at = now_ms()


def principal_from_session(s: Session, token: str) -> Principal | None:
    row = s.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(token)))
    t = now_ms()
    if row is None or row.revoked_at is not None or row.expires_at < t:
        return None
    user = s.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    if t - row.last_seen_at > 60_000:
        row.last_seen_at = t
    role = Role(user.role)
    return Principal(
        kind="user", user_id=user.id, role=role, scopes=ROLE_SCOPES[role], email=user.email, via_cookie=True
    )


def principal_from_api_key(s: Session, key: str) -> Principal | None:
    row = s.scalar(select(ApiKey).where(ApiKey.key_hash == token_hash(key)))
    t = now_ms()
    if row is None or row.revoked_at is not None or (row.expires_at is not None and row.expires_at < t):
        return None
    user = s.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    role = Role(user.role)
    # A key can never exceed its owner's current role.
    scopes = frozenset(Scope(x) for x in row.scopes) & ROLE_SCOPES[role]
    if row.last_used_at is None or t - row.last_used_at > 60_000:
        row.last_used_at = t
    return Principal(
        kind="api_key", user_id=user.id, api_key_id=row.id, role=role, scopes=scopes, email=user.email
    )


def create_api_key(
    s: Session, user_id: str, name: str, scopes: list[str], expires_in_days: int | None = None
) -> tuple[ApiKey, str]:
    user = s.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    try:
        requested = frozenset(Scope(x) for x in scopes)
    except ValueError as exc:
        raise ValidationFailed(f"unknown scope in {scopes}") from exc
    allowed = ROLE_SCOPES[Role(user.role)]
    if not requested <= allowed:
        raise PermissionDenied("requested scopes exceed your role", details={"allowed": sorted(allowed)})
    if not requested:
        raise ValidationFailed("at least one scope is required")
    key, prefix = new_api_key()
    row = ApiKey(
        user_id=user_id,
        name=name[:120],
        prefix=prefix,
        key_hash=token_hash(key),
        scopes=sorted(requested),
        expires_at=None if expires_in_days is None else now_ms() + expires_in_days * 24 * HOUR_MS,
    )
    s.add(row)
    s.flush()
    return row, key


def revoke_api_key(s: Session, user_id: str, key_id: str, *, as_admin: bool = False) -> None:
    row = s.get(ApiKey, key_id)
    if row is None or (row.user_id != user_id and not as_admin):
        raise NotFound("API key not found")
    if row.revoked_at is None:
        row.revoked_at = now_ms()


def set_role(s: Session, user_id: str, role: Role, *, actor_id: str) -> User:
    user = s.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    if user_id == actor_id and role != Role.ADMIN:
        raise ValidationFailed("admins cannot remove their own admin role")
    user.role = role.value
    return user
