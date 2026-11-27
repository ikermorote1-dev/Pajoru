"""System 05 — AI Market Investigator endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus.api.deps import AdminPrincipal, ReadPrincipal, ResearchPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import ERROR_RESPONSES
from nexus.core.timeutil import to_ms
from nexus.db.models import Investigation
from nexus.investigator import service

router = APIRouter(prefix="/investigations", tags=["ai-investigator"], responses=ERROR_RESPONSES)


class InvestigationIn(BaseModel):
    question: str = Field(min_length=5, max_length=2000)
    series_ids: list[int] | None = Field(default=None, max_length=6)
    start: str | None = None
    end: str | None = None
    run_async: bool = True


@router.post("", summary="Start an investigation (evidence-locked, verified report)")
def create(body: InvestigationIn, principal: ResearchPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    params = {
        "series_ids": body.series_ids,
        "start": to_ms(body.start) if body.start else None,
        "end": to_ms(body.end) if body.end else None,
    }
    inv = service.create(s, principal.user_id, body.question, params)
    if body.run_async:
        job = services.queue.enqueue(
            "investigator.run", {"investigation_id": inv.id}, owner_id=principal.user_id, session=s
        )
        inv.job_id = job.id
        return {**service.out(inv, full=False), "poll": f"/api/v1/jobs/{job.id}"}
    s.commit()
    service.execute(services, inv.id)
    s.expire_all()
    return service.out(service.get(s, inv.id, principal.user_id))


@router.get("", summary="Your investigations")
def list_(principal: ResearchPrincipal, s: SessionDep, limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    rows = s.scalars(
        select(Investigation)
        .where(Investigation.owner_id == principal.user_id)
        .order_by(Investigation.created_at.desc())
        .limit(limit)
    )
    return {"items": [service.out(r, full=False) for r in rows]}


@router.get("/agents", summary="Agents, roles and their tool permissions")
def agents(_: ReadPrincipal) -> dict[str, Any]:
    return {"items": service.agents_catalogue()}


@router.get("/llm-usage", summary="LLM calls, tokens and cost by provider/model (admin)")
def llm_usage(_: AdminPrincipal, s: SessionDep) -> dict[str, Any]:
    return service.usage(s)


@router.get("/{inv_id}", summary="Investigation with evidence ledger, trace and verified report")
def get(inv_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    return service.out(service.get(s, inv_id, principal.user_id))
