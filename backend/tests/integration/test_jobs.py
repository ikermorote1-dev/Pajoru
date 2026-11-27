from __future__ import annotations

import threading
from typing import Any

from sqlalchemy import update

from nexus.core.errors import ValidationFailed
from nexus.db.models import Job
from nexus.jobs.queue import JobContext, job_handler
from nexus.jobs.worker import Worker, active_workers
from nexus.services import Services

CALLS: list[str] = []


@job_handler("test.echo")
def _echo(ctx: JobContext) -> dict[str, Any]:
    ctx.progress(0.5, "half", force=True)
    CALLS.append(ctx.job_id)
    return {"echo": ctx.params["x"]}


@job_handler("test.flaky")
def _flaky(ctx: JobContext) -> dict[str, Any]:
    if ctx.attempt < 2:
        raise RuntimeError("transient")
    return {"attempt": ctx.attempt}


@job_handler("test.invalid")
def _invalid(ctx: JobContext) -> dict[str, Any]:
    raise ValidationFailed("bad input")


def test_enqueue_run_complete(db_services: Services) -> None:
    job = db_services.queue.enqueue("test.echo", {"x": 42})
    assert Worker(db_services).drain() == 1
    done = db_services.queue.get(job.id)
    assert done.status == "succeeded" and done.result == {"echo": 42} and done.progress == 1.0
    assert active_workers(db_services)


def test_retryable_failure_is_retried(db_services: Services) -> None:
    job = db_services.queue.enqueue("test.flaky", {}, max_attempts=3)
    w = Worker(db_services)
    w.run_once()
    assert db_services.queue.get(job.id).status == "queued"
    with db_services.db.session() as s:  # skip the backoff delay
        s.execute(update(Job).where(Job.id == job.id).values(run_after=0))
    w.run_once()
    final = db_services.queue.get(job.id)
    assert final.status == "succeeded" and final.result == {"attempt": 2}


def test_domain_errors_are_not_retried_and_are_tracked(db_services: Services) -> None:
    job = db_services.queue.enqueue("test.invalid", {}, max_attempts=5)
    Worker(db_services).run_once()
    final = db_services.queue.get(job.id)
    assert final.status == "failed" and "bad input" in (final.error or "")


def test_unknown_job_type_fails(db_services: Services) -> None:
    job = db_services.queue.enqueue("test.nope", {})
    Worker(db_services).run_once()
    assert db_services.queue.get(job.id).status == "failed"


def test_priority_order(db_services: Services) -> None:
    low = db_services.queue.enqueue("test.echo", {"x": 1}, priority=0)
    high = db_services.queue.enqueue("test.echo", {"x": 2}, priority=10)
    claimed = db_services.queue.claim("w1")
    assert claimed is not None and claimed.id == high.id
    assert low.id != high.id


def test_stale_job_is_requeued(db_services: Services) -> None:
    job = db_services.queue.enqueue("test.echo", {"x": 1})
    claimed = db_services.queue.claim("dead-worker")
    assert claimed is not None
    with db_services.db.session() as s:
        s.execute(update(Job).where(Job.id == job.id).values(heartbeat_at=0))
    assert db_services.queue.requeue_stale() == 1
    assert db_services.queue.get(job.id).status == "queued"


def test_cancel(db_services: Services) -> None:
    job = db_services.queue.enqueue("test.echo", {"x": 1})
    assert db_services.queue.cancel(job.id)
    assert Worker(db_services).drain() == 0
    assert db_services.queue.get(job.id).status == "cancelled"


def test_concurrent_workers_never_double_claim(db_services: Services) -> None:
    ids = {db_services.queue.enqueue("test.echo", {"x": i}).id for i in range(30)}
    claimed: list[str] = []
    lock = threading.Lock()

    def run(name: str) -> None:
        while True:
            job = db_services.queue.claim(name)
            if job is None:
                return
            with lock:
                claimed.append(job.id)

    threads = [threading.Thread(target=run, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(claimed) == sorted(ids)
