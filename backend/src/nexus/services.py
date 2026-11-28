"""Application service container shared by the API, the worker and the CLI."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from nexus.config import Settings
from nexus.control.errors import ErrorTracker
from nexus.core.objectstore import LocalObjectStore, MemoryObjectStore, ObjectStore
from nexus.db.engine import Database
from nexus.db.models import Base
from nexus.jobs.queue import JobQueue

if TYPE_CHECKING:
    from nexus.api.ratelimit import RateLimiter
    from nexus.jobs.worker import Worker

log = logging.getLogger(__name__)


@dataclass
class Services:
    settings: Settings
    db: Database
    store: ObjectStore
    queue: JobQueue
    errors: ErrorTracker
    limiter: RateLimiter | None = None
    _worker_thread: threading.Thread | None = field(default=None, repr=False)
    _worker_stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _worker: Worker | None = field(default=None, repr=False)

    @classmethod
    def create(cls, settings: Settings, *, migrate: bool = True, memory_store: bool = False) -> Services:
        db = Database(settings.database_url)
        if migrate:
            init_schema(db)
            from nexus.risk.service import seed_builtin_profiles

            seed_builtin_profiles(db)
        store: ObjectStore = MemoryObjectStore() if memory_store else LocalObjectStore(settings.object_store_path)
        services = cls(
            settings=settings,
            db=db,
            store=store,
            queue=JobQueue(db, visibility_timeout_s=settings.job_visibility_timeout_s),
            errors=ErrorTracker(db),
        )
        from nexus.api.ratelimit import build_rate_limiter

        services.limiter = build_rate_limiter(settings)
        register_all_handlers()
        return services

    # ------------------------------------------------------------------ embedded worker
    def start_embedded_worker(self) -> None:
        from nexus.jobs.worker import Worker

        if self._worker_thread is not None:
            return
        self._worker = Worker(self, worker_id="embedded")
        self._worker_stop.clear()
        thread = threading.Thread(
            target=self._worker.run_forever,
            args=(self._worker_stop, self.settings.worker_poll_interval_s),
            name="nexus-embedded-worker",
            daemon=True,
        )
        thread.start()
        self._worker_thread = thread

    def stop_embedded_worker(self) -> None:
        if self._worker_thread is None:
            return
        self._worker_stop.set()
        self._worker_thread.join(timeout=10)
        self._worker_thread = None

    def close(self) -> None:
        self.stop_embedded_worker()
        self.db.dispose()


def init_schema(db: Database) -> None:
    """Apply migrations (file databases, PostgreSQL) or create tables (in-memory SQLite)."""
    if db.url in ("sqlite://", "sqlite:///:memory:"):
        Base.metadata.create_all(db.engine)
        return
    from nexus.db.migrate import upgrade

    upgrade(db.url)


def register_all_handlers() -> None:
    """Import modules that register job handlers (side effect: decorator registration)."""
    import importlib

    for module in (
        "nexus.data.jobs",
        "nexus.risk.jobs",
        "nexus.butterfly.service",
        "nexus.quant.jobs",
        "nexus.investigator.service",
        "nexus.network.service",
    ):
        try:
            importlib.import_module(module)
        except ModuleNotFoundError as exc:
            if exc.name != module:
                raise
            log.debug("job module not available yet: %s", module)
