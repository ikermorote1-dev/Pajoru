"""System 09 — Market Memory endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus.api.deps import ResearchPrincipal, SessionDep
from nexus.api.schemas import ERROR_RESPONSES
from nexus.core.errors import NotFound
from nexus.db.models import Hypothesis
from nexus.memory import service

router = APIRouter(prefix="/memory", tags=["market-memory"], responses=ERROR_RESPONSES)


@router.get("/search", summary="Hybrid lexical + latent-semantic search over your research memory")
def search(
    principal: ResearchPrincipal,
    s: SessionDep,
    q: str = Query(min_length=1, max_length=300),
    kind: str | None = None,
    k: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    return {"items": service.search(s, principal.user_id, q, kind=kind, k=k), "method": "bm25+lsa"}


@router.get("/items", summary="Memory items")
def items(
    principal: ResearchPrincipal,
    s: SessionDep,
    kind: str | None = None,
    bookmarked: bool | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    rows = service.list_items(s, principal.user_id, kind=kind, bookmarked=bookmarked, limit=limit)
    return {"items": [service.item_out(m) for m in rows]}


class NoteIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(default="", max_length=50_000)
    tags: list[str] = Field(default_factory=list, max_length=30)
    links: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    kind: str = Field(default="note", pattern="^(note|bookmark|discovery)$")


@router.post("/items", summary="Create a note, bookmark or discovery")
def create(body: NoteIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    item = service.create_note(
        s, principal.user_id, title=body.title, body=body.body, tags=body.tags, links=body.links, kind=body.kind
    )
    return service.item_out(item)


@router.get("/items/{item_id}", summary="One memory item")
def get(item_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    return service.item_out(service.get_item(s, item_id, principal.user_id))


class PatchIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=50_000)
    tags: list[str] | None = Field(default=None, max_length=30)
    bookmarked: bool | None = None


@router.patch("/items/{item_id}", summary="Edit or bookmark a memory item")
def patch(item_id: str, body: PatchIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    item = service.get_item(s, item_id, principal.user_id, write=True)
    for field in ("title", "body", "tags", "bookmarked"):
        value = getattr(body, field)
        if value is not None:
            setattr(item, field, value)
    return service.item_out(item)


@router.delete("/items/{item_id}", summary="Delete a memory item")
def delete(item_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, bool]:
    item = service.get_item(s, item_id, principal.user_id, write=True)
    s.delete(item)
    return {"deleted": True}


class HypothesisIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    statement: str = Field(min_length=3, max_length=5000)
    rationale: str | None = Field(default=None, max_length=5000)


@router.get("/hypotheses", summary="Your hypotheses with full version history")
def hypotheses(principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    rows = s.scalars(
        select(Hypothesis).where(Hypothesis.owner_id == principal.user_id).order_by(Hypothesis.updated_at.desc())
    )
    return {
        "items": [service.hypothesis_out(s, h) for h in rows],
        "transitions": {k: sorted(v) for k, v in service.TRANSITIONS.items()},
    }


@router.post("/hypotheses", summary="Propose a hypothesis (status: hypothesis)")
def create_hypothesis(body: HypothesisIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    h = service.create_hypothesis(
        s, principal.user_id, title=body.title, statement=body.statement, rationale=body.rationale
    )
    return service.hypothesis_out(s, h)


class RevisionIn(BaseModel):
    status: str = Field(pattern="^(proposed|testing|supported|rejected|inconclusive)$")
    statement: str | None = Field(default=None, max_length=5000)
    rationale: str | None = Field(default=None, max_length=5000)
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


@router.post("/hypotheses/{hypothesis_id}/versions", summary="Add an immutable version (status transition)")
def revise(hypothesis_id: str, body: RevisionIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    h = service.revise_hypothesis(
        s,
        principal.user_id,
        hypothesis_id,
        status=body.status,
        statement=body.statement,
        rationale=body.rationale,
        evidence=body.evidence,
    )
    return service.hypothesis_out(s, h)


@router.get("/hypotheses/{hypothesis_id}", summary="One hypothesis")
def get_hypothesis(hypothesis_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    h = s.get(Hypothesis, hypothesis_id)
    if h is None or h.owner_id != principal.user_id:
        raise NotFound("hypothesis not found")
    return service.hypothesis_out(s, h)
