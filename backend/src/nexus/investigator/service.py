"""AI Market Investigator service: persistence, jobs and usage statistics (System 05)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.epistemics import MethodCard, Status, register
from nexus.core.errors import NotFound
from nexus.core.timeutil import now_ms
from nexus.db.models import Investigation, LLMCall
from nexus.investigator.agents import run_pipeline
from nexus.investigator.llm import ProviderChain
from nexus.investigator.tools import AGENTS, PERMISSIONS
from nexus.jobs.queue import JobContext, job_handler

INVESTIGATION = register(
    MethodCard(
        id="investigator.report",
        name="Evidence-locked investigation report",
        system="ai_investigator",
        status=Status.CALCULATED,
        summary="Eight agents with enforced tool permissions build an evidence ledger from deterministic analytics; "
        "the report generator writes claims citing evidence ids; the verifier checks every number, date, "
        "asset and causal phrase against the cited evidence and rejects forward-looking language.",
        limitations=(
            "The verifier checks consistency with evidence, not the truth of the underlying data.",
            "Event matching is temporal proximity within the Event database; it never establishes cause.",
            "With the offline provider the wording is template-based.",
        ),
    )
)


def create(s: Session, owner_id: str | None, question: str, params: dict[str, Any]) -> Investigation:
    inv = Investigation(owner_id=owner_id, question=question[:4000], params=params, status="queued")
    s.add(inv)
    s.flush()
    return inv


def execute(services: Any, inv_id: str) -> dict[str, Any]:
    chain = ProviderChain.from_settings(services.settings, services.db)
    with services.db.session() as s:
        inv = s.get_one(Investigation, inv_id)
        inv.status = "running"
        question, params = inv.question, dict(inv.params)
    try:
        with services.db.session() as s:
            result = run_pipeline(
                s,
                chain,
                question,
                series_ids=params.get("series_ids"),
                start=params.get("start"),
                end=params.get("end"),
                investigation_id=inv_id,
            )
    except Exception as exc:
        with services.db.session() as s:
            inv = s.get_one(Investigation, inv_id)
            inv.status = "failed"
            inv.error = f"{type(exc).__name__}: {exc}"
            inv.finished_at = now_ms()
        raise
    with services.db.session() as s:
        inv = s.get_one(Investigation, inv_id)
        inv.result = result
        inv.grounding_score = result["report"]["grounding"]["score"]
        inv.status = "succeeded"
        inv.finished_at = now_ms()
        from nexus.memory.indexer import index_investigation

        index_investigation(s, inv)
    return {"investigation_id": inv_id, "grounding": result["report"]["grounding"]}


@job_handler("investigator.run")
def run_job(ctx: JobContext) -> dict[str, Any]:
    ctx.progress(0.05, "planning", force=True)
    return execute(ctx.services, ctx.params["investigation_id"])


def out(inv: Investigation, *, full: bool = True) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": inv.id,
        "question": inv.question,
        "status": inv.status,
        "grounding_score": inv.grounding_score,
        "created_at": inv.created_at,
        "finished_at": inv.finished_at,
        "job_id": inv.job_id,
        "error": inv.error,
        "method_id": INVESTIGATION.id,
        "epistemic_status": INVESTIGATION.status.value,
    }
    if full:
        base["result"] = inv.result
        base["methodology"] = INVESTIGATION.model_dump(mode="json")
    elif inv.result:
        base["title"] = inv.result.get("report", {}).get("title")
    return base


def get(s: Session, inv_id: str, owner_id: str | None) -> Investigation:
    inv = s.get(Investigation, inv_id)
    if inv is None or inv.owner_id != owner_id:
        raise NotFound("investigation not found")
    return inv


def agents_catalogue() -> list[dict[str, Any]]:
    return [{"agent": a, "role": AGENTS[a], "tools": sorted(PERMISSIONS[a])} for a in AGENTS]


def usage(s: Session) -> dict[str, Any]:
    rows = s.execute(
        select(
            LLMCall.provider,
            LLMCall.model,
            LLMCall.status,
            func.count(),
            func.sum(LLMCall.input_tokens),
            func.sum(LLMCall.output_tokens),
            func.sum(LLMCall.cost_usd),
            func.avg(LLMCall.latency_ms),
        ).group_by(LLMCall.provider, LLMCall.model, LLMCall.status)
    ).all()
    return {
        "items": [
            {
                "provider": p,
                "model": m,
                "status": st,
                "calls": int(n),
                "input_tokens": int(i or 0),
                "output_tokens": int(o or 0),
                "cost_usd": float(c or 0.0),
                "avg_latency_ms": float(lat or 0.0),
            }
            for p, m, st, n, i, o, c, lat in rows
        ]
    }
