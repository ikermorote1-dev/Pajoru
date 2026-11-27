"""Nexus Research Network (System 12): publications, reproducibility verification, forks, reviews, leaderboard.

The leaderboard ranks **research quality**, never returns. The quality score is computed only
from: independent reproductions, out-of-sample validation, multiple-testing control, documented
limitations, input data quality and structured peer reviews. A unit test asserts that changing a
publication's performance metrics leaves its score unchanged.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.core.errors import NotFound, PermissionDenied, ValidationFailed
from nexus.core.hashing import hash_object
from nexus.core.runs import execute
from nexus.core.timeutil import now_ms
from nexus.db.models import Experiment, Publication, Review, Series, Verification
from nexus.jobs.queue import JobContext, job_handler

REVIEW_CHECKLIST = (
    "question_clearly_stated",
    "data_sources_documented",
    "no_look_ahead",
    "out_of_sample_evidence",
    "costs_included",
    "limitations_discussed",
    "conclusions_follow_from_evidence",
)

WEIGHTS = {
    "reproducibility": 0.30,
    "out_of_sample": 0.20,
    "multiple_testing": 0.15,
    "limitations": 0.10,
    "data_quality": 0.10,
    "peer_review": 0.15,
}


def quality_components(s: Session, pub: Publication) -> dict[str, float]:
    """Each component in [0, 1]. Deliberately blind to returns, Sharpe ratios or P&L."""
    verifs = list(s.scalars(select(Verification).where(Verification.publication_id == pub.id)))
    reproduced_by = {v.requested_by for v in verifs if v.status == "reproduced"}
    failed = any(v.status == "mismatch" for v in verifs)
    independent = [u for u in reproduced_by if u != pub.owner_id]
    reproducibility = 0.0 if failed else (1.0 if independent else (0.5 if reproduced_by else 0.0))

    spec = pub.manifest.get("spec", {})
    kind = pub.manifest.get("kind", "")
    result = pub.manifest.get("result_summary", {})
    if kind == "quant.experiment":
        method = (spec.get("validation") or {}).get("method", "single")
        out_of_sample = 1.0 if method == "walk_forward" else (0.7 if method == "holdout" else 0.0)
        multiple_testing = (0.6 if result.get("trials_counted") else 0.0) + (0.4 if result.get("has_pbo") else 0.0)
    else:  # simulations / notebooks: not a performance claim; neutral credit
        out_of_sample = 0.5
        multiple_testing = 0.5
    text = f"{pub.abstract} {pub.limitations}".strip()
    limitations = min(1.0, len(pub.limitations.strip()) / 200.0) if pub.limitations else 0.0
    if not text:
        limitations = 0.0
    scores = []
    for d in pub.manifest.get("data", []):
        series = s.get(Series, d.get("series_id")) if d.get("series_id") else None
        q = (series.quality or {}).get("score") if series else None
        if q is not None:
            scores.append(float(q) / 100.0)
    data_quality = sum(scores) / len(scores) if scores else 0.5
    reviews = list(s.scalars(select(Review).where(Review.publication_id == pub.id)))
    if reviews:
        per = [sum(1 for k in REVIEW_CHECKLIST if r.checklist.get(k)) / len(REVIEW_CHECKLIST) for r in reviews]
        peer_review = sum(per) / len(per)
    else:
        peer_review = 0.0
    return {
        "reproducibility": reproducibility,
        "out_of_sample": out_of_sample,
        "multiple_testing": min(1.0, multiple_testing),
        "limitations": limitations,
        "data_quality": data_quality,
        "peer_review": peer_review,
    }


def quality_score(components: dict[str, float]) -> float:
    return round(100.0 * sum(WEIGHTS[k] * components[k] for k in WEIGHTS), 1)


def refresh_quality(s: Session, pub: Publication) -> dict[str, Any]:
    comp = quality_components(s, pub)
    pub.quality = {"components": comp, "score": quality_score(comp), "weights": WEIGHTS, "updated_at": now_ms()}
    return pub.quality


def publish(
    s: Session,
    owner_id: str | None,
    *,
    experiment_id: str,
    title: str,
    abstract: str,
    limitations: str,
    parent_id: str | None = None,
) -> Publication:
    exp = s.get(Experiment, experiment_id)
    if exp is None or exp.owner_id != owner_id:
        raise NotFound("experiment not found")
    if exp.status != "succeeded" or not exp.result:
        raise ValidationFailed("only finished experiments can be published")
    r = exp.result
    summary = {
        "trials_counted": r.get("trials_counted"),
        "has_pbo": bool(r.get("pbo")),
        "verdict": (r.get("verdict") or {}).get("label"),
        "summary": r.get("summary"),
    }
    manifest = {
        "kind": exp.kind,
        "spec": exp.params,
        "data": exp.manifest.get("data", []),
        "engine": exp.manifest.get("engine", {}),
        "result_summary": summary,
        "experiment_id": exp.id,
        "experiment_version": exp.version,
    }
    version = 1
    if parent_id:
        parent = s.get(Publication, parent_id)
        if parent is None or parent.owner_id != owner_id:
            raise NotFound("parent publication not found")
        version = parent.version + 1
    pub = Publication(
        owner_id=owner_id,
        source_kind=exp.kind,
        source_id=exp.id,
        title=title,
        abstract=abstract,
        limitations=limitations,
        manifest=manifest,
        manifest_hash=hash_object({k: v for k, v in manifest.items() if k != "engine"}),
        result_hash=exp.result_hash,
        version=version,
        parent_id=parent_id,
        visibility="public",
    )
    s.add(pub)
    s.flush()
    refresh_quality(s, pub)
    return pub


def pub_out(s: Session, p: Publication, *, full: bool = False) -> dict[str, Any]:
    verifs = list(
        s.scalars(
            select(Verification).where(Verification.publication_id == p.id).order_by(Verification.created_at.desc())
        )
    )
    out: dict[str, Any] = {
        "id": p.id,
        "title": p.title,
        "abstract": p.abstract,
        "limitations": p.limitations,
        "kind": p.source_kind,
        "owner_id": p.owner_id,
        "version": p.version,
        "parent_id": p.parent_id,
        "created_at": p.created_at,
        "manifest_hash": p.manifest_hash,
        "result_hash": p.result_hash,
        "quality": p.quality,
        "verifications": [
            {
                "id": v.id,
                "status": v.status,
                "requested_by": v.requested_by,
                "created_at": v.created_at,
                "finished_at": v.finished_at,
                "details": v.details,
            }
            for v in verifs[:20]
        ],
        "reviews": len(list(s.scalars(select(Review.id).where(Review.publication_id == p.id)))),
        "status": "hypothesis" if p.source_kind == "quant.experiment" else "simulated",
    }
    if full:
        out["manifest"] = p.manifest
        exp = s.get(Experiment, p.source_id)
        out["result"] = exp.result if exp else None
    return out


def request_verification(s: Session, pub: Publication, user_id: str | None) -> Verification:
    v = Verification(publication_id=pub.id, requested_by=user_id, status="queued")
    s.add(v)
    s.flush()
    return v


def run_verification(s: Session, verification_id: str) -> dict[str, Any]:
    v = s.get_one(Verification, verification_id)
    pub = s.get_one(Publication, v.publication_id)
    try:
        out = execute(pub.manifest["kind"], s, dict(pub.manifest["spec"]))
    except Exception as exc:
        v.status, v.finished_at = "error", now_ms()
        v.details = {"error": f"{type(exc).__name__}: {exc}"}
        refresh_quality(s, pub)
        return {"status": v.status}
    old = {d.get("sha256") for d in pub.manifest.get("data", [])}
    new = {d.get("sha256") for d in out["manifest"]["data"]}
    # Different input data is never a reproduction, even if the output happens to match.
    if old != new:
        v.status = "data_drift"
    elif out["result_hash"] == pub.result_hash:
        v.status = "reproduced"
    else:
        v.status = "mismatch"
    v.result_hash = out["result_hash"]
    v.finished_at = now_ms()
    v.details = {
        "original_hash": pub.result_hash,
        "rerun_hash": out["result_hash"],
        "data_changed": old != new,
        "result_matches": out["result_hash"] == pub.result_hash,
        "engine_then": pub.manifest.get("engine"),
        "engine_now": out["manifest"]["engine"],
    }
    refresh_quality(s, pub)
    return {"status": v.status, "verification_id": v.id}


@job_handler("network.verify")
def verify_job(ctx: JobContext) -> dict[str, Any]:
    with ctx.services.db.session() as s:
        return run_verification(s, ctx.params["verification_id"])


def fork(s: Session, pub: Publication, user_id: str | None) -> Experiment:
    if user_id is None:
        raise PermissionDenied("sign in to fork")
    spec = dict(pub.manifest["spec"])
    spec["name"] = f"Fork of {pub.title}"[:200]
    exp = Experiment(
        owner_id=user_id,
        kind=pub.manifest["kind"],
        name=spec["name"],
        version=1,
        parent_id=None,
        params=spec,
        manifest={"forked_from_publication": pub.id},
        status="queued",
    )
    s.add(exp)
    s.flush()
    exp.manifest = {"forked_from_publication": pub.id, "lineage_root": exp.id}
    return exp


def review(s: Session, pub: Publication, user_id: str | None, checklist: dict[str, bool], comment: str) -> Review:
    if user_id == pub.owner_id:
        raise PermissionDenied("authors cannot review their own publication")
    unknown = set(checklist) - set(REVIEW_CHECKLIST)
    if unknown:
        raise ValidationFailed(f"unknown checklist items {sorted(unknown)}", details={"items": list(REVIEW_CHECKLIST)})
    r = Review(publication_id=pub.id, reviewer_id=user_id, checklist=checklist, comment=comment)
    s.add(r)
    s.flush()
    refresh_quality(s, pub)
    return r


def leaderboard(s: Session, limit: int = 50) -> list[dict[str, Any]]:
    pubs = list(s.scalars(select(Publication).where(Publication.visibility == "public")))
    rows = []
    for p in pubs:
        q = refresh_quality(s, p)
        rows.append(
            {
                "id": p.id,
                "title": p.title,
                "kind": p.source_kind,
                "version": p.version,
                "owner_id": p.owner_id,
                "score": q["score"],
                "components": q["components"],
            }
        )
    rows.sort(key=lambda r: (-r["score"], r["title"]))
    for i, r in enumerate(rows, start=1):
        r["rank"] = i
    return rows[:limit]
