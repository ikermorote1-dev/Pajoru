"""Password hashing, token generation and role/scope model.

Passwords use scrypt from the standard library (no native dependency).
Session tokens and API keys are random, shown once, and stored as SHA-256 hashes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from enum import StrEnum

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
API_KEY_PREFIX = "nxk_"


class Role(StrEnum):
    VIEWER = "viewer"
    RESEARCHER = "researcher"
    ADMIN = "admin"


class Scope(StrEnum):
    READ = "read"  # read market data, analytics, public research
    RESEARCH = "research"  # create experiments, simulations, investigations, memory
    ADMIN = "admin"  # control center, users, audit


ROLE_SCOPES: dict[Role, frozenset[Scope]] = {
    Role.VIEWER: frozenset({Scope.READ}),
    Role.RESEARCHER: frozenset({Scope.READ, Scope.RESEARCH}),
    Role.ADMIN: frozenset({Scope.READ, Scope.RESEARCH, Scope.ADMIN}),
}


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError("password must have at least 10 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    salt_b64 = base64.b64encode(salt).decode()
    digest_b64 = base64.b64encode(digest).decode()
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_b64}${digest_b64}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        # Spend comparable time to avoid user enumeration through timing.
        hashlib.scrypt(b"x", salt=b"0" * 16, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
        return False
    try:
        algo, n, r, p, salt_b64, digest_b64 = stored.split("$")
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    salt = base64.b64decode(salt_b64)
    expected = base64.b64decode(digest_b64)
    actual = hashlib.scrypt(password.encode(), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
    return hmac.compare_digest(actual, expected)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_api_key() -> tuple[str, str]:
    """Return (full_key, display_prefix). The full key is shown to the user once."""
    key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key[:12]


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def ip_fingerprint(ip: str | None, secret: bytes) -> str | None:
    """Keyed hash of an IP address: lets us group requests without storing the IP."""
    if not ip:
        return None
    return hmac.new(secret, ip.encode(), hashlib.sha256).hexdigest()
