"""Usage analytics, audit trail and Prometheus metrics (Systems 10 and 11).

Rows are buffered in memory and flushed in batches so request latency does not
depend on audit writes. ``flush()`` is called periodically and at shutdown.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram

from nexus.db.engine import Database
from nexus.db.models import ApiUsage, AuditLog

log = logging.getLogger(__name__)


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "nexus_http_requests_total",
            "HTTP requests",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "nexus_http_request_duration_seconds",
            "HTTP request latency",
            ["method", "route"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
            registry=self.registry,
        )
        self.jobs = Counter("nexus_jobs_total", "Jobs finished", ["type", "status"], registry=self.registry)


class TelemetryRecorder:
    def __init__(self, db: Database, *, max_buffer: int = 500) -> None:
        self.db = db
        self.max_buffer = max_buffer
        self._usage: list[dict[str, Any]] = []
        self._audit: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def usage(self, row: dict[str, Any]) -> None:
        with self._lock:
            self._usage.append(row)
            full = len(self._usage) >= self.max_buffer
        if full:
            self.flush()

    def audit(self, row: dict[str, Any]) -> None:
        with self._lock:
            self._audit.append(row)
            full = len(self._audit) >= self.max_buffer
        if full:
            self.flush()

    def flush(self) -> None:
        with self._lock:
            usage, self._usage = self._usage, []
            audit, self._audit = self._audit, []
        if not usage and not audit:
            return
        try:
            with self.db.session() as s:
                if usage:
                    s.bulk_insert_mappings(ApiUsage.__mapper__, usage)
                if audit:
                    s.bulk_insert_mappings(AuditLog.__mapper__, audit)
        except Exception:
            log.exception(
                "failed to flush telemetry", extra={"usage_rows": len(usage), "audit_rows": len(audit)}
            )

    def start(self, interval_s: float = 2.0) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.wait(interval_s):
                self.flush()

        self._thread = threading.Thread(target=loop, name="nexus-telemetry", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        self.flush()
