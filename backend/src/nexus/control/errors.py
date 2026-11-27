"""Error tracking: unhandled exceptions grouped by fingerprint (System 11)."""

from __future__ import annotations

import hashlib
import logging
import traceback
from typing import Any

from nexus.core.logging import redact
from nexus.core.timeutil import now_ms
from nexus.db.engine import Database
from nexus.db.models import ErrorEvent

log = logging.getLogger(__name__)


def fingerprint(exc: BaseException) -> tuple[str, str]:
    """Stable fingerprint: exception type + innermost frame inside the nexus package."""
    frames = traceback.extract_tb(exc.__traceback__)
    location = "unknown"
    for frame in reversed(frames):
        if "/nexus/" in frame.filename.replace("\\", "/"):
            location = f"{frame.filename.rsplit('/nexus/', 1)[-1]}:{frame.name}"
            break
    else:
        if frames:
            location = f"{frames[-1].filename.rsplit('/', 1)[-1]}:{frames[-1].name}"
    key = f"{type(exc).__module__}.{type(exc).__qualname__}|{location}"
    return hashlib.sha256(key.encode()).hexdigest(), location


class ErrorTracker:
    def __init__(self, db: Database) -> None:
        self.db = db

    def capture(self, exc: BaseException, *, context: dict[str, Any] | None = None) -> str | None:
        try:
            fp, location = fingerprint(exc)
            sample = {
                "traceback": redact("".join(traceback.format_exception(exc, limit=12))),
                "context": redact(context or {}),
            }
            with self.db.session() as s:
                row = s.get(ErrorEvent, fp)
                if row is None:
                    s.add(
                        ErrorEvent(
                            fingerprint=fp,
                            exc_type=f"{type(exc).__module__}.{type(exc).__qualname__}",
                            message=str(redact(str(exc)))[:2000],
                            location=location,
                            sample=sample,
                        )
                    )
                else:
                    row.count += 1
                    row.last_seen = now_ms()
                    row.message = str(redact(str(exc)))[:2000]
                    row.sample = sample
                    row.resolved = False
            return fp
        except Exception:
            log.exception("failed to record error event")
            return None
