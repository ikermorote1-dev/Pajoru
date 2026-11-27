"""Shared request/response schemas for the public API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from nexus.core.epistemics import Provenance, Status, Uncertainty


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class ResultEnvelope(BaseModel):
    """Every analytical response: value + epistemic status + provenance."""

    model_config = ConfigDict(
        json_schema_extra={"description": "See ARCHITECTURE.md §2 (epistemic contract)."}
    )

    status: Status
    value: Any
    provenance: Provenance
    uncertainty: Uncertainty | None = None
    warnings: list[str] = Field(default_factory=list)


class JobRef(BaseModel):
    job_id: str
    status: str
    poll: str = Field(description="URL to poll for job status")


class JobOut(BaseModel):
    id: str
    type: str
    status: str
    progress: float
    message: str | None
    attempts: int
    created_at: int
    started_at: int | None
    finished_at: int | None
    result: dict[str, Any] | None
    error: str | None


class Page[T](BaseModel):
    items: list[T]
    total: int | None = None
    next_cursor: str | None = None


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Missing scope or CSRF token"},
    404: {"model": ErrorEnvelope, "description": "Not found"},
    422: {"model": ErrorEnvelope, "description": "Validation failed or insufficient data"},
    429: {"model": ErrorEnvelope, "description": "Rate limited (see Retry-After)"},
}
