"""System 11 — Nexus Control Center endpoints (admin)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from nexus.api.deps import AdminPrincipal, ReadPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import ERROR_RESPONSES
from nexus.control import service, users
from nexus.core.errors import NotFound, ValidationFailed
from nexus.core.security import Role
from nexus.db.models import ErrorEvent, User

router = APIRouter(prefix="/control", tags=["control-center"], responses=ERROR_RESPONSES)


@router.get("/status", summary="System status: database, Redis, workers, jobs, cache")
def status(_: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    return service.status(services)


@router.get("/data-sources", summary="Freshness and quality of every series")
def data_sources(_: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    return {"items": service.data_sources(s)}


@router.get("/models", summary="Model health (convergence of fitted models)")
def models(_: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    return {"items": service.model_health(s)}


@router.get("/jobs", summary="Background jobs (admin)")
def jobs(
    _: AdminPrincipal, s: SessionDep, status: str | None = None, limit: int = Query(100, ge=1, le=500)
) -> dict[str, Any]:
    return {"items": service.jobs(s, status_filter=status, limit=limit)}


@router.post("/jobs/{job_id}/retry", summary="Re-queue a failed or cancelled job (admin)")
def retry(job_id: str, _: AdminPrincipal, s: SessionDep) -> dict[str, bool]:
    return {"requeued": service.retry_job(s, job_id)}


@router.get("/audit", summary="Audit log of mutating requests (admin)")
def audit(
    _: AdminPrincipal, s: SessionDep, principal_id: str | None = None, limit: int = Query(200, ge=1, le=1000)
) -> dict[str, Any]:
    return {"items": service.audit(s, principal_id=principal_id, limit=limit)}


@router.get("/errors", summary="Grouped error reports (admin)")
def errors(_: AdminPrincipal, s: SessionDep, include_resolved: bool = False) -> dict[str, Any]:
    return {"items": service.errors(s, include_resolved=include_resolved)}


@router.post("/errors/{fingerprint}/resolve", summary="Mark an error group resolved (admin)")
def resolve(fingerprint: str, _: AdminPrincipal, s: SessionDep) -> dict[str, bool]:
    row = s.get(ErrorEvent, fingerprint)
    if row is None:
        raise NotFound("error group not found")
    row.resolved = True
    return {"resolved": True}


@router.get("/usage", summary="API usage analytics (admin)")
def usage(
    request: Request, _: AdminPrincipal, s: SessionDep, hours: int = Query(24, ge=1, le=24 * 90)
) -> dict[str, Any]:
    telemetry = getattr(request.app.state, "telemetry", None)  # created in the app lifespan
    if telemetry is not None:
        telemetry.flush()
    return service.usage(s, hours=hours)


@router.get("/users", summary="Users and roles (admin)")
def list_users(_: AdminPrincipal, s: SessionDep) -> dict[str, Any]:
    return {"items": service.users(s)}


class UserPatch(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


@router.patch("/users/{user_id}", summary="Change a user's role or deactivate them (admin)")
def patch_user(user_id: str, body: UserPatch, principal: AdminPrincipal, s: SessionDep) -> dict[str, Any]:
    assert principal.user_id is not None
    if body.role is not None:
        users.set_role(s, user_id, body.role, actor_id=principal.user_id)
    user = s.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    if body.is_active is not None:
        if user_id == principal.user_id and not body.is_active:
            raise ValidationFailed("admins cannot deactivate their own account")
        user.is_active = body.is_active
    return {"id": user.id, "role": user.role, "is_active": user.is_active}
