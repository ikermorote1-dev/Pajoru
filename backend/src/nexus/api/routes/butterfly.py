"""System 04 — Butterfly Engine endpoints (simulated scenarios)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from nexus.api.deps import ReadPrincipal, ResearchPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import ERROR_RESPONSES, ResultEnvelope
from nexus.butterfly import service
from nexus.butterfly.models import MODELS
from nexus.butterfly.service import ScenarioSpec
from nexus.core.errors import NotFound
from nexus.db.models import Experiment
from nexus.quant import experiments

router = APIRouter(prefix="/butterfly", tags=["butterfly-engine"], responses=ERROR_RESPONSES)


def _out(res: Any) -> dict[str, Any]:
    out: dict[str, Any] = res.model_dump(mode="json")
    return out


@router.get("/models", summary="Available stochastic models")
def models(_: ReadPrincipal) -> dict[str, Any]:
    return {"items": list(MODELS), "disclaimer": service.DISCLAIMER}


@router.post("/scenario", response_model=ResultEnvelope, summary="Run a Monte Carlo scenario (simulated)")
def scenario(spec: ScenarioSpec, _: ReadPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    return _out(service.scenario(s, spec, max_paths=services.settings.max_mc_paths))


class SensitivityIn(BaseModel):
    base: ScenarioSpec
    metric: str = Field(default="p_loss_10")


@router.post("/sensitivity", response_model=ResultEnvelope, summary="One-at-a-time sensitivity (tornado)")
def sensitivity(body: SensitivityIn, _: ReadPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    base = body.base.model_copy(update={"n_paths": min(body.base.n_paths, 3000)})
    return _out(service.sensitivity(s, base, metric=body.metric, max_paths=services.settings.max_mc_paths))


class CompareIn(BaseModel):
    scenarios: list[ScenarioSpec] = Field(min_length=2, max_length=6)


@router.post("/compare", response_model=ResultEnvelope, summary="Compare scenarios side by side")
def compare(body: CompareIn, _: ReadPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    return _out(service.compare(s, body.scenarios, max_paths=services.settings.max_mc_paths))


@router.post("/simulations", summary="Save a scenario as a reproducible, publishable simulation")
def save(spec: ScenarioSpec, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    exp = experiments.create(s, "butterfly.scenario", spec.model_dump(), principal.user_id)
    experiments.execute_experiment(s, exp)
    from nexus.memory.indexer import index_experiment

    index_experiment(s, exp)
    return experiments.experiment_out(exp)


@router.get(
    "/simulations/{exp_id}/report.md",
    response_class=PlainTextResponse,
    summary="Markdown scientific report of a saved simulation",
)
def report(exp_id: str, principal: ResearchPrincipal, s: SessionDep) -> str:
    exp = s.get(Experiment, exp_id)
    if exp is None or exp.owner_id != principal.user_id or exp.kind != "butterfly.scenario" or not exp.result:
        raise NotFound("simulation not found")
    prov = {
        "data_snapshots": [d.get("sha256") for d in (exp.manifest or {}).get("data", [])],
        "engine_version": (exp.manifest or {}).get("engine", {}).get("nexus", ""),
    }
    return service.markdown_report(exp.result, prov)
