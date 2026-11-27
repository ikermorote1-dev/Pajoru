"""System 08 — Quant Laboratory endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus.api.deps import ReadPrincipal, ResearchPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import ERROR_RESPONSES
from nexus.core.errors import NotFound
from nexus.core.hashing import result_hash
from nexus.core.runs import execute
from nexus.data.access import load_window
from nexus.db.models import Experiment
from nexus.quant import experiments
from nexus.quant.experiments import ExperimentSpec
from nexus.quant.notebook import ANALYSES, NotebookSpec
from nexus.quant.signals import get_signal, leakage_audit

router = APIRouter(prefix="/quant", tags=["quant-laboratory"], responses=ERROR_RESPONSES)


@router.get("/signals", summary="Causal signal library with parameter spaces")
def signals(_: ReadPrincipal) -> dict[str, Any]:
    return {"items": experiments.signals_catalogue()}


@router.get("/signals/{name}/leakage-audit", summary="Truncation-invariance audit of a signal on a series")
def audit(
    name: str, series_id: int, _: ReadPrincipal, s: SessionDep, cuts: int = Query(12, ge=2, le=50)
) -> dict[str, Any]:
    spec = get_signal(name)
    w = load_window(s, series_id, min_bars=300)
    if spec.needs_funding:
        raise NotFound("funding signals are audited inside experiments (they need a funding series)")
    return {
        "status": "calculated",
        "value": leakage_audit(spec, w.bars, {}, cuts=cuts),
        "data_snapshot": w.snapshot.sha256,
    }


class ExperimentIn(BaseModel):
    spec: ExperimentSpec
    parent_id: str | None = None
    run_async: bool = True


@router.post("/experiments", summary="Create (and run) a versioned experiment")
def create_experiment(
    body: ExperimentIn, principal: ResearchPrincipal, s: SessionDep, services: ServicesDep
) -> dict[str, Any]:
    exp = experiments.create(s, "quant.experiment", body.spec.model_dump(), principal.user_id, parent_id=body.parent_id)
    if body.run_async:
        job = services.queue.enqueue("quant.run", {"experiment_id": exp.id}, owner_id=principal.user_id, session=s)
        exp.job_id = job.id
        return {**experiments.experiment_out(exp, full=False), "poll": f"/api/v1/jobs/{job.id}"}
    experiments.execute_experiment(s, exp)
    return experiments.experiment_out(exp)


@router.get("/experiments", summary="Your experiments (latest first)")
def list_experiments(
    principal: ResearchPrincipal, s: SessionDep, kind: str | None = None, limit: int = Query(50, ge=1, le=200)
) -> dict[str, Any]:
    stmt = select(Experiment).where(Experiment.owner_id == principal.user_id)
    if kind:
        stmt = stmt.where(Experiment.kind == kind)
    rows = s.scalars(stmt.order_by(Experiment.created_at.desc()).limit(limit))
    return {"items": [experiments.experiment_out(e, full=False) for e in rows]}


def _get(s: SessionDep, exp_id: str, user_id: str | None) -> Experiment:
    exp = s.get(Experiment, exp_id)
    if exp is None or exp.owner_id != user_id:
        raise NotFound("experiment not found")
    return exp


@router.get("/experiments/{exp_id}", summary="Experiment with manifest and result")
def get_experiment(exp_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    return experiments.experiment_out(_get(s, exp_id, principal.user_id))


@router.get("/experiments/{exp_id}/lineage", summary="All versions of an experiment lineage")
def lineage(exp_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    exp = _get(s, exp_id, principal.user_id)
    root = experiments.lineage_root(s, exp)
    rows = s.scalars(select(Experiment).where(Experiment.owner_id == principal.user_id).order_by(Experiment.version))
    items = [
        experiments.experiment_out(e, full=False)
        for e in rows
        if e.id == root or (e.manifest or {}).get("lineage_root") == root
    ]
    return {"root": root, "items": items, "trials": len(items)}


@router.post("/experiments/{exp_id}/rerun", summary="Re-execute from the manifest and compare result hashes")
def rerun(exp_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    exp = _get(s, exp_id, principal.user_id)
    if exp.result_hash is None:
        raise NotFound("experiment has no result to compare")
    out = execute(exp.kind, s, dict(exp.params))
    old_data = {d.get("sha256") for d in (exp.manifest or {}).get("data", [])}
    new_data = {d.get("sha256") for d in out["manifest"]["data"]}
    if old_data != new_data:
        status = "data_drift"  # different input data is never a reproduction
    elif out["result_hash"] == exp.result_hash:
        status = "reproduced"
    else:
        status = "mismatch"
    return {
        "status": status,
        "original_hash": exp.result_hash,
        "rerun_hash": out["result_hash"],
        "data_changed": old_data != new_data,
        "engine": out["manifest"]["engine"],
    }


@router.get("/notebooks/analyses", summary="Analyses allowed in notebook cells")
def notebook_analyses(_: ReadPrincipal) -> dict[str, Any]:
    return {"items": sorted(ANALYSES)}


class NotebookIn(BaseModel):
    spec: NotebookSpec
    parent_id: str | None = None


@router.post("/notebooks", summary="Run a declarative research notebook")
def run_notebook(
    body: NotebookIn, principal: ResearchPrincipal, s: SessionDep, services: ServicesDep
) -> dict[str, Any]:
    exp = experiments.create(s, "quant.notebook", body.spec.model_dump(), principal.user_id, parent_id=body.parent_id)
    job = services.queue.enqueue("quant.run", {"experiment_id": exp.id}, owner_id=principal.user_id, session=s)
    exp.job_id = job.id
    return {**experiments.experiment_out(exp, full=False), "poll": f"/api/v1/jobs/{job.id}"}


class HashIn(BaseModel):
    result: dict[str, Any] = Field(description="a result object to hash with the engine's canonical rules")


@router.post("/hash", summary="Canonical result hash (for external reproducibility checks)")
def hash_result(body: HashIn, _: ReadPrincipal) -> dict[str, str]:
    return {"result_hash": result_hash(body.result)}
