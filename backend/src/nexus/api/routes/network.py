"""System 12 — Nexus Research Network endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus.api.deps import ReadPrincipal, ResearchPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import ERROR_RESPONSES
from nexus.core.errors import NotFound
from nexus.db.models import Publication
from nexus.network import service
from nexus.network.service import REVIEW_CHECKLIST, WEIGHTS
from nexus.quant.experiments import experiment_out

router = APIRouter(prefix="/network", tags=["research-network"], responses=ERROR_RESPONSES)


def _pub(s: SessionDep, pub_id: str) -> Publication:
    pub = s.get(Publication, pub_id)
    if pub is None or pub.visibility != "public":
        raise NotFound("publication not found")
    return pub


class PublishIn(BaseModel):
    experiment_id: str
    title: str = Field(min_length=5, max_length=300)
    abstract: str = Field(min_length=20, max_length=10_000)
    limitations: str = Field(default="", max_length=10_000)
    parent_id: str | None = None


@router.post("/publications", summary="Publish a finished experiment or simulation with its manifest")
def publish(body: PublishIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    pub = service.publish(
        s,
        principal.user_id,
        experiment_id=body.experiment_id,
        title=body.title,
        abstract=body.abstract,
        limitations=body.limitations,
        parent_id=body.parent_id,
    )
    return service.pub_out(s, pub, full=True)


@router.get("/publications", summary="Public research")
def list_publications(_: ReadPrincipal, s: SessionDep, limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    rows = s.scalars(
        select(Publication)
        .where(Publication.visibility == "public")
        .order_by(Publication.created_at.desc())
        .limit(limit)
    )
    return {"items": [service.pub_out(s, p) for p in rows]}


@router.get("/publications/{pub_id}", summary="Publication with manifest, result and verification history")
def get_publication(pub_id: str, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    return service.pub_out(s, _pub(s, pub_id), full=True)


@router.get("/publications/{pub_id}/versions", summary="Version history of a publication")
def versions(pub_id: str, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    pub = _pub(s, pub_id)
    chain = [pub]
    while chain[-1].parent_id:
        parent = s.get(Publication, chain[-1].parent_id)
        if parent is None:
            break
        chain.append(parent)
    children = list(s.scalars(select(Publication).where(Publication.parent_id == pub.id)))
    return {"items": [service.pub_out(s, p) for p in reversed(chain)] + [service.pub_out(s, c) for c in children]}


@router.post("/publications/{pub_id}/verify", status_code=202, summary="Re-run the manifest and compare hashes")
def verify(pub_id: str, principal: ResearchPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    pub = _pub(s, pub_id)
    v = service.request_verification(s, pub, principal.user_id)
    job = services.queue.enqueue("network.verify", {"verification_id": v.id}, owner_id=principal.user_id, session=s)
    v.job_id = job.id
    return {"verification_id": v.id, "job_id": job.id, "poll": f"/api/v1/jobs/{job.id}"}


@router.post("/publications/{pub_id}/fork", summary="Copy a publication's spec into your own experiment")
def fork(pub_id: str, principal: ResearchPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    exp = service.fork(s, _pub(s, pub_id), principal.user_id)
    job = services.queue.enqueue("quant.run", {"experiment_id": exp.id}, owner_id=principal.user_id, session=s)
    exp.job_id = job.id
    return {**experiment_out(exp, full=False), "poll": f"/api/v1/jobs/{job.id}"}


class ReviewIn(BaseModel):
    checklist: dict[str, bool]
    comment: str = Field(default="", max_length=10_000)


@router.post("/publications/{pub_id}/reviews", summary="Structured peer review")
def review(pub_id: str, body: ReviewIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    pub = _pub(s, pub_id)
    r = service.review(s, pub, principal.user_id, body.checklist, body.comment)
    return {"id": r.id, "quality": pub.quality}


@router.get("/leaderboard", summary="Ranking by research quality (returns are not an input)")
def leaderboard(_: ReadPrincipal, s: SessionDep, limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    return {
        "items": service.leaderboard(s, limit),
        "weights": WEIGHTS,
        "review_checklist": list(REVIEW_CHECKLIST),
        "note": "Scores reward reproducibility, out-of-sample validation, multiple-testing control, documented "
        "limitations, data quality and peer review. Trading performance is deliberately excluded.",
    }
