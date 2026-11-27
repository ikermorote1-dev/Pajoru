"""Database-backed job queue (ADR-005).

* PostgreSQL: ``SELECT … FOR UPDATE SKIP LOCKED`` so several workers never claim the same job.
* Other dialects (SQLite): compare-and-set update; SQLite serialises writers.
* Stale jobs (no heartbeat within the visibility timeout) are re-queued or failed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from nexus.core.errors import NexusError, NotFound
from nexus.core.timeutil import now_ms
from nexus.db.engine import Database
from nexus.db.models import Job

if TYPE_CHECKING:
    from nexus.services import Services

log = logging.getLogger(__name__)

TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


class JobCancelled(Exception):
    pass


@dataclass
class JobContext:
    job_id: str
    job_type: str
    params: dict[str, Any]
    owner_id: str | None
    services: Services
    attempt: int = 1
    _last_progress_ms: int = field(default=0, repr=False)

    def progress(self, fraction: float, message: str | None = None, *, force: bool = False) -> None:
        """Report progress (0..1). Throttled to one DB write per 250 ms."""
        t = now_ms()
        if not force and t - self._last_progress_ms < 250:
            return
        self._last_progress_ms = t
        self.services.queue.heartbeat(self.job_id, progress=max(0.0, min(1.0, fraction)), message=message)

    def check_cancelled(self) -> None:
        if self.services.queue.status(self.job_id) == "cancelled":
            raise JobCancelled(self.job_id)


Handler = Callable[[JobContext], dict[str, Any]]
_HANDLERS: dict[str, Handler] = {}


def job_handler(name: str) -> Callable[[Handler], Handler]:
    def decorator(fn: Handler) -> Handler:
        if name in _HANDLERS and _HANDLERS[name] is not fn:
            raise ValueError(f"duplicate job handler {name}")
        _HANDLERS[name] = fn
        return fn

    return decorator


def get_handler(name: str) -> Handler | None:
    return _HANDLERS.get(name)


def registered_job_types() -> list[str]:
    return sorted(_HANDLERS)


class JobQueue:
    def __init__(self, db: Database, *, visibility_timeout_s: int = 600) -> None:
        self.db = db
        self.visibility_timeout_ms = visibility_timeout_s * 1000

    # ------------------------------------------------------------------ producer side
    def enqueue(
        self,
        job_type: str,
        params: dict[str, Any],
        *,
        owner_id: str | None = None,
        priority: int = 0,
        max_attempts: int = 3,
        delay_ms: int = 0,
        session: Session | None = None,
    ) -> Job:
        """Queue a job. Pass ``session`` to insert it in the caller's transaction (atomic with other writes)."""
        job = Job(
            type=job_type,
            params=params,
            owner_id=owner_id,
            priority=priority,
            max_attempts=max_attempts,
            run_after=now_ms() + delay_ms,
        )
        if session is not None:
            session.add(job)
            session.flush()
        else:
            with self.db.session() as s:
                s.add(job)
                s.flush()
                s.refresh(job)
                s.expunge(job)
        log.info("job enqueued", extra={"job": job.id, "job_type": job_type})
        return job

    def get(self, job_id: str) -> Job:
        with self.db.session() as s:
            job = s.get(Job, job_id)
            if job is None:
                raise NotFound(f"job {job_id} not found")
            s.expunge(job)
            return job

    def status(self, job_id: str) -> str:
        with self.db.session() as s:
            value = s.scalar(select(Job.status).where(Job.id == job_id))
            if value is None:
                raise NotFound(f"job {job_id} not found")
            return value

    def cancel(self, job_id: str) -> bool:
        with self.db.session() as s:
            res = s.execute(
                update(Job)
                .where(Job.id == job_id, Job.status.in_(("queued", "running")))
                .values(status="cancelled", finished_at=now_ms())
            )
            return bool(getattr(res, "rowcount", 0))

    # ------------------------------------------------------------------ consumer side
    def claim(self, worker_id: str) -> Job | None:
        t = now_ms()
        with self.db.session() as s:
            if self.db.dialect == "postgresql":
                job = s.scalars(
                    select(Job)
                    .where(Job.status == "queued", Job.run_after <= t)
                    .order_by(Job.priority.desc(), Job.created_at.asc())
                    .limit(1)
                    .with_for_update(skip_locked=True)
                ).first()
                if job is None:
                    return None
                job.status = "running"
                job.locked_by = worker_id
                job.started_at = job.started_at or t
                job.heartbeat_at = t
                job.attempts += 1
                s.flush()
                s.expunge(job)
                return job
            for _ in range(5):  # compare-and-set loop
                candidate = s.scalar(
                    select(Job.id)
                    .where(Job.status == "queued", Job.run_after <= t)
                    .order_by(Job.priority.desc(), Job.created_at.asc())
                    .limit(1)
                )
                if candidate is None:
                    return None
                res = s.execute(
                    update(Job)
                    .where(Job.id == candidate, Job.status == "queued")
                    .values(
                        status="running",
                        locked_by=worker_id,
                        started_at=func.coalesce(Job.started_at, t),
                        heartbeat_at=t,
                        attempts=Job.attempts + 1,
                    )
                )
                if getattr(res, "rowcount", 0) == 1:
                    s.flush()
                    job = s.get(Job, candidate, populate_existing=True)
                    assert job is not None
                    s.expunge(job)
                    return job
            return None

    def heartbeat(self, job_id: str, *, progress: float | None = None, message: str | None = None) -> None:
        values: dict[str, Any] = {"heartbeat_at": now_ms()}
        if progress is not None:
            values["progress"] = progress
        if message is not None:
            values["message"] = message[:300]
        with self.db.session() as s:
            s.execute(update(Job).where(Job.id == job_id, Job.status == "running").values(**values))

    def complete(self, job_id: str, result: dict[str, Any]) -> None:
        with self.db.session() as s:
            s.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == "running")
                .values(status="succeeded", result=result, progress=1.0, finished_at=now_ms(), locked_by=None)
            )

    def fail(self, job_id: str, error: str, *, retryable: bool) -> str:
        """Fail or re-queue a job. Returns the new status."""
        with self.db.session() as s:
            job = s.get(Job, job_id)
            if job is None or job.status != "running":
                return job.status if job else "missing"
            if retryable and job.attempts < job.max_attempts:
                job.status = "queued"
                job.locked_by = None
                job.error = error[:4000]
                job.run_after = now_ms() + int(1000 * 2 ** min(job.attempts, 8))
            else:
                job.status = "failed"
                job.error = error[:4000]
                job.finished_at = now_ms()
                job.locked_by = None
            return job.status

    def requeue_stale(self) -> int:
        """Recover jobs whose worker died (no heartbeat within the visibility timeout)."""
        cutoff = now_ms() - self.visibility_timeout_ms
        count = 0
        with self.db.session() as s:
            stale = s.scalars(select(Job).where(Job.status == "running", Job.heartbeat_at < cutoff)).all()
            for job in stale:
                count += 1
                if job.attempts < job.max_attempts:
                    job.status = "queued"
                    job.locked_by = None
                    job.message = "re-queued after missed heartbeat"
                else:
                    job.status = "failed"
                    job.error = "worker heartbeat lost"
                    job.finished_at = now_ms()
        if count:
            log.warning("stale jobs recovered", extra={"count": count})
        return count

    def stats(self) -> dict[str, int]:
        with self.db.session() as s:
            rows = s.execute(select(Job.status, func.count()).group_by(Job.status)).all()
        return {status: int(n) for status, n in rows}


def is_retryable(exc: BaseException) -> bool:
    """Domain errors (bad input, insufficient data) are deterministic: retrying will not help."""
    return not isinstance(exc, NexusError | ValueError | TypeError | KeyError | JobCancelled)
