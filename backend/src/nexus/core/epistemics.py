"""Epistemic contract: every analytical value carries a status and its provenance.

See ARCHITECTURE.md §2. The six statuses are mutually exclusive and are rendered
as badges in the UI. Analytical kernels return plain values; services wrap them
with :meth:`MethodCard.result`, so methodology and limitations travel with every
number.
"""

from __future__ import annotations

import time
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from nexus import __version__


class Status(StrEnum):
    """Epistemic status of a value."""

    OBSERVED = "observed"
    CALCULATED = "calculated"
    ESTIMATED = "estimated"
    HYPOTHESIS = "hypothesis"
    SIMULATED = "simulated"
    UNKNOWN = "unknown"


STATUS_MEANING: dict[Status, str] = {
    Status.OBSERVED: "Raw data as delivered by a provider, after validation.",
    Status.CALCULATED: "Deterministic function of observed data; same input gives the same output.",
    Status.ESTIMATED: "Statistical estimate with sampling uncertainty.",
    Status.HYPOTHESIS: "A claim proposed for testing; not established.",
    Status.SIMULATED: "Output of a stochastic model under stated assumptions and seed; not a forecast.",
    Status.UNKNOWN: "Information the system does not have.",
}


class Uncertainty(BaseModel):
    """Uncertainty attached to an estimate or a simulation."""

    model_config = ConfigDict(frozen=True)

    kind: str = Field(description="'ci' (confidence interval), 'se' (standard error) or 'mc_se'.")
    level: float | None = Field(default=None, description="Confidence level for intervals, e.g. 0.95.")
    low: float | None = None
    high: float | None = None
    standard_error: float | None = None
    note: str | None = None


class Provenance(BaseModel):
    """How a value was produced."""

    method_id: str
    method: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    data_snapshots: list[str] = Field(
        default_factory=list, description="SHA-256 snapshot hashes of the input data slices."
    )
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)
    seed: int | None = None
    engine_version: str = __version__
    computed_at: int = Field(default_factory=lambda: int(time.time() * 1000))


class Result[T](BaseModel):
    """A value with its epistemic status and provenance."""

    status: Status
    value: T
    provenance: Provenance
    uncertainty: Uncertainty | None = None
    warnings: list[str] = Field(default_factory=list)


class MethodCard(BaseModel):
    """Methodology description for one analytical method.

    Cards are registered globally so the API can list every method with its
    assumptions and limitations (``GET /api/v1/methods``).
    """

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    system: str
    status: Status
    summary: str
    assumptions: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    causal: bool = Field(
        default=True,
        description="True when the value at time t only uses data up to t (usable point-in-time).",
    )

    def result[T](
        self,
        value: T,
        *,
        parameters: dict[str, Any] | None = None,
        snapshots: list[str] | None = None,
        uncertainty: Uncertainty | None = None,
        warnings: list[str] | None = None,
        seed: int | None = None,
        status: Status | None = None,
    ) -> Result[T]:
        limitations = list(self.limitations)
        if not self.causal:
            limitations.append(
                "Uses the full sample (non-causal); values at time t depend on later data. "
                "Do not use for point-in-time decisions."
            )
        return Result[T](
            status=status or self.status,
            value=value,
            provenance=Provenance(
                method_id=self.id,
                method=self.name,
                parameters=parameters or {},
                data_snapshots=snapshots or [],
                assumptions=list(self.assumptions),
                limitations=limitations,
                references=list(self.references),
                seed=seed,
            ),
            uncertainty=uncertainty,
            warnings=warnings or [],
        )


_REGISTRY: dict[str, MethodCard] = {}


def register(card: MethodCard) -> MethodCard:
    """Register a method card; ids must be unique."""
    existing = _REGISTRY.get(card.id)
    if existing is not None and existing != card:
        raise ValueError(f"method card id already registered with different content: {card.id}")
    _REGISTRY[card.id] = card
    return card


def method_cards() -> list[MethodCard]:
    return sorted(_REGISTRY.values(), key=lambda c: c.id)


def get_card(method_id: str) -> MethodCard:
    return _REGISTRY[method_id]
