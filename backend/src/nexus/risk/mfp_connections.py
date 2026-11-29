"""Server-side holding of MyFundedPerps API keys.

The developer guide asks integrations to keep keys server-side and never put them in browser code. The web
app therefore sends a key once, to ``POST /api/v1/risk/mfp/connect``; the key stays in this process's memory
and the browser keeps only an opaque, expiring connection token (``mfpc_…``) for its later requests.

* Tokens are random (256 bits), expire 60 minutes after their last use, and can be dropped at any time.
* Keys are never written to disk, logged or returned. A restart forgets every connection.
* The store is per process: run one API process (the default) or put a key-value store behind it.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass

from nexus.core.errors import ValidationFailed

PREFIX = "mfpc_"
TTL_S = 3600.0
MAX_CONNECTIONS = 5000


@dataclass
class _Held:
    key: str
    environment: str
    used_at: float


_HELD: dict[str, _Held] = {}
_LOCK = threading.Lock()


def _expire(now: float) -> None:
    for token in [t for t, h in _HELD.items() if now - h.used_at > TTL_S]:
        del _HELD[token]


def hold(api_key: str, environment: str) -> str:
    """Keep the key; return the token the browser will use instead of it."""
    now = time.monotonic()
    token = PREFIX + secrets.token_urlsafe(32)
    with _LOCK:
        _expire(now)
        if len(_HELD) >= MAX_CONNECTIONS:
            oldest = min(_HELD, key=lambda t: _HELD[t].used_at)
            del _HELD[oldest]
        _HELD[token] = _Held(api_key.strip(), environment, now)
    return token


def is_token(value: str) -> bool:
    return value.startswith(PREFIX)


def resolve(token: str) -> str:
    """The key behind a token; refreshes its expiry."""
    now = time.monotonic()
    with _LOCK:
        _expire(now)
        held = _HELD.get(token)
        if held is None:
            raise ValidationFailed("this MyFundedPerps connection has expired; paste the API key again")
        held.used_at = now
        return held.key


def drop(token: str) -> bool:
    with _LOCK:
        return _HELD.pop(token, None) is not None


def reset() -> None:
    with _LOCK:
        _HELD.clear()
