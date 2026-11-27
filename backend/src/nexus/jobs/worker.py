"""Job worker: claims jobs, runs registered handlers, records heartbeats."""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import traceback
from typing import TYPE_CHECKING

from sqlalchemy import select

from nexus.core.logging import job_id_var
from nexus.core.timeutil import now_ms
from nexus.db.models import WorkerHeartbeat
from nexus.jobs.queue import JobCancelled, JobContext, get_handler, is_retryable

if TYPE_CHECKING:
    from nexus.services import Services

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, services: Services, *, worker_id: str | None = None) -> None:
        self.services = services
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}"
        self.jobs_done = 0
        self._last_beat = 0
        self._last_stale_check = 0

    def _beat(self, current_job: str | None = None) -> None:
        t = now_ms()
        with self.services.db.session() as s:
            hb = s.get(WorkerHeartbeat, self.worker_id)
            if hb is None:
                hb = WorkerHeartbeat(worker_id=self.worker_id, hostname=socket.gethostname(), started_at=t)
                s.add(hb)
            hb.last_seen_at = t
            hb.jobs_done = self.jobs_done
            hb.current_job_id = current_job
        self._last_beat = t

    def run_once(self) -> bool:
        """Claim and run one job. Returns False when the queue is empty."""
        queue = self.services.queue
        if now_ms() - self._last_stale_check > 30_000:
            queue.requeue_stale()
            self._last_stale_check = now_ms()
        job = queue.claim(self.worker_id)
        if job is None:
            if now_ms() - self._last_beat > 10_000:
                self._beat()
            return False
        token = job_id_var.set(job.id)
        self._beat(job.id)
        started = time.perf_counter()
        try:
            handler = get_handler(job.type)
            if handler is None:
                queue.fail(job.id, f"no handler registered for job type {job.type!r}", retryable=False)
                return True
            ctx = JobContext(
                job_id=job.id,
                job_type=job.type,
                params=dict(job.params),
                owner_id=job.owner_id,
                services=self.services,
                attempt=job.attempts,
            )
            result = handler(ctx)
            queue.complete(job.id, result)
            log.info(
                "job succeeded",
                extra={"job_type": job.type, "duration_ms": round((time.perf_counter() - started) * 1000)},
            )
        except JobCancelled:
            log.info("job cancelled", extra={"job_type": job.type})
        except Exception as exc:
            status = queue.fail(
                job.id,
                f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=8)}",
                retryable=is_retryable(exc),
            )
            log.warning("job failed", extra={"job_type": job.type, "new_status": status}, exc_info=True)
            self.services.errors.capture(exc, context={"job_id": job.id, "job_type": job.type})
        finally:
            self.jobs_done += 1
            self._beat(None)
            job_id_var.reset(token)
        return True

    def drain(self, max_jobs: int = 1000) -> int:
        """Run until the queue is empty (used by tests and the CLI)."""
        n = 0
        while n < max_jobs and self.run_once():
            n += 1
        return n

    def run_forever(self, stop: threading.Event, poll_interval_s: float = 0.5) -> None:
        log.info("worker started", extra={"worker_id": self.worker_id})
        while not stop.is_set():
            try:
                worked = self.run_once()
            except Exception:
                log.exception("worker loop error")
                worked = False
            if not worked:
                stop.wait(poll_interval_s)
        log.info("worker stopped", extra={"worker_id": self.worker_id})


def active_workers(services: Services, *, within_ms: int = 60_000) -> list[WorkerHeartbeat]:
    cutoff = now_ms() - within_ms
    with services.db.session() as s:
        rows = list(s.scalars(select(WorkerHeartbeat).where(WorkerHeartbeat.last_seen_at >= cutoff)))
        for r in rows:
            s.expunge(r)
        return rows
