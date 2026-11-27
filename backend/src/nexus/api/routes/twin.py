"""System 02 — Market Twin endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from nexus.api.deps import ReadPrincipal, SessionDep
from nexus.api.schemas import ERROR_RESPONSES, ResultEnvelope
from nexus.core.timeutil import to_ms
from nexus.twin import service

router = APIRouter(prefix="/twin", tags=["market-twin"], responses=ERROR_RESPONSES)


class NetworkIn(BaseModel):
    series_ids: list[int] = Field(min_length=2, max_length=60)
    start: str | None = None
    end: str | None = None
    resolution: str | None = Field(default=None, pattern="^(1h|4h|1d)$")
    method: str = Field(default="pearson", pattern="^(pearson|spearman)$")
    threshold: float = Field(default=0.5, ge=0, le=1)
    window: int | None = Field(default=None, ge=20, le=20_000, description="rolling window for the timeline")
    step: int | None = Field(default=None, ge=1, le=20_000)


@router.post("/network", response_model=ResultEnvelope, summary="Correlation network with optional timeline")
def network(body: NetworkIn, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    res = service.network(
        s,
        body.series_ids,
        to_ms(body.start) if body.start else None,
        to_ms(body.end) if body.end else None,
        resolution=body.resolution,
        method=body.method,
        threshold=body.threshold,
        window=body.window,
        step=body.step,
    )
    out: dict[str, Any] = res.model_dump(mode="json")
    return out
