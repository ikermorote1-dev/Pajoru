"""System 07 — Event Intelligence endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from nexus.api.deps import ReadPrincipal, ResearchPrincipal, SessionDep
from nexus.api.schemas import ERROR_RESPONSES, ResultEnvelope
from nexus.core.errors import NotFound
from nexus.core.timeutil import to_ms
from nexus.db.models import Event
from nexus.events import service
from nexus.events.service import CATEGORIES, event_out

router = APIRouter(prefix="/events", tags=["event-intelligence"], responses=ERROR_RESPONSES)


@router.get("", summary="Documented, detected and synthetic events")
def list_events(
    _: ReadPrincipal,
    s: SessionDep,
    category: str | None = None,
    origin: str | None = None,
    start: str | None = None,
    end: str | None = None,
    q: str | None = Query(None, max_length=100),
    limit: int = Query(500, ge=1, le=2000),
) -> dict[str, Any]:
    rows = service.list_events(
        s,
        category=category,
        origin=origin,
        start=to_ms(start) if start else None,
        end=to_ms(end) if end else None,
        q=q,
        limit=limit,
    )
    return {"items": [event_out(e) for e in rows], "categories": list(CATEGORIES)}


@router.get("/{event_id}", summary="One event with its source")
def get_event(event_id: str, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    ev = s.get(Event, event_id)
    if ev is None:
        raise NotFound("event not found")
    return event_out(ev)


class EventIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    category: str
    occurs_at: str
    known_at: str | None = None
    precision: str = Field(default="day", pattern="^(second|minute|hour|day)$")
    scheduled: bool = False
    description: str | None = Field(default=None, max_length=4000)
    assets: list[str] = Field(default_factory=list, max_length=50)
    source_name: str = Field(min_length=3, max_length=300)
    source_url: str | None = Field(default=None, max_length=600, pattern=r"^https?://")
    tags: list[str] = Field(default_factory=list, max_length=20)


@router.post("", summary="Submit a documented event (a source is mandatory)")
def create_event(body: EventIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    data = body.model_dump()
    data["occurs_at"] = to_ms(body.occurs_at)
    data["known_at"] = to_ms(body.known_at) if body.known_at else None
    return event_out(service.create_documented(s, data, principal.user_id))


class PromoteIn(BaseModel):
    series_id: int
    threshold: float = Field(default=8.0, ge=4.0, le=50.0)


@router.post("/detect", summary="Record large return shocks of a series as detected events")
def detect(body: PromoteIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    created = service.promote_anomalies(s, body.series_id, threshold=body.threshold, user_id=principal.user_id)
    return {"created": [event_out(e) for e in created]}


class StudyIn(BaseModel):
    series_ids: list[int] = Field(min_length=1, max_length=12)
    event_ids: list[str] | None = Field(default=None, max_length=500)
    category: str | None = None
    synthetic_truth: bool = False
    pre: int = Field(default=24, ge=1, le=2000)
    post: int = Field(default=24, ge=2, le=2000)
    baseline: int = Field(default=168, ge=20, le=5000)
    gap: int = Field(default=6, ge=0, le=500)
    placebo_draws: int = Field(default=300, ge=0, le=2000)
    seed: int = Field(default=0, ge=0)


@router.post("/study", response_model=ResultEnvelope, summary="Event study across assets")
def event_study(body: StudyIn, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    res = service.study(
        s,
        body.series_ids,
        event_ids=body.event_ids,
        category=body.category,
        synthetic_truth=body.synthetic_truth,
        pre=body.pre,
        post=body.post,
        baseline=body.baseline,
        gap=body.gap,
        placebo_draws=body.placebo_draws,
        seed=body.seed,
    )
    out: dict[str, Any] = res.model_dump(mode="json")
    return out
