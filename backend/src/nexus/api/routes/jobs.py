"""Background job status (all heavy work runs through the queue)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from nexus.api.deps import AnyPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import JobOut
from nexus.core.errors import NotFound
from nexus.core.security import Scope
from nexus.db.models import Job

router = APIRouter(prefix="/jobs", tags=["jobs"])


def job_out(job: Job) -> JobOut:
    return JobOut(
        id=job.id,
        type=job.type,
        status=job.status,
        progress=job.progress,
        message=job.message,
        attempts=job.attempts,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        result=job.result,
        error=(job.error or "").split("\n", 1)[0] or None,
    )


def _visible(job: Job, principal: Any) -> bool:
    return job.owner_id is None or job.owner_id == principal.user_id or principal.has(Scope.ADMIN)


@router.get("/{job_id}", response_model=JobOut, summary="Job status, progress and result")
def get_job(job_id: str, principal: AnyPrincipal, services: ServicesDep) -> JobOut:
    principal.require(Scope.READ)
    job = services.queue.get(job_id)
    if not _visible(job, principal):
        raise NotFound(f"job {job_id} not found")
    return job_out(job)


@router.post("/{job_id}/cancel", summary="Cancel a queued or running job")
def cancel_job(job_id: str, principal: AnyPrincipal, services: ServicesDep) -> dict[str, bool]:
    principal.require(Scope.RESEARCH)
    job = services.queue.get(job_id)
    if not _visible(job, principal) or (job.owner_id is None and not principal.has(Scope.ADMIN)):
        raise NotFound(f"job {job_id} not found")
    return {"cancelled": services.queue.cancel(job_id)}


@router.get("", summary="Your recent jobs")
def list_jobs(principal: AnyPrincipal, s: SessionDep, limit: int = 50) -> dict[str, Any]:
    principal.require(Scope.RESEARCH)
    stmt = select(Job).order_by(Job.created_at.desc()).limit(min(limit, 200))
    if not principal.has(Scope.ADMIN):
        stmt = stmt.where(Job.owner_id == principal.user_id)
    return {"items": [job_out(j).model_dump() for j in s.scalars(stmt)]}
