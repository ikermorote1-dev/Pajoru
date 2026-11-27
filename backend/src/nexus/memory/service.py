"""Market Memory: notes, bookmarks, versioned hypotheses and hybrid search (System 09)."""

from __future__ import annotations

import threading
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from nexus.core.errors import NotFound, PermissionDenied, ValidationFailed
from nexus.core.timeutil import now_ms
from nexus.db.models import Hypothesis, HypothesisVersion, MemoryItem
from nexus.memory.search import HybridIndex

TRANSITIONS: dict[str, set[str]] = {
    "proposed": {"testing", "rejected"},
    "testing": {"supported", "rejected", "inconclusive"},
    "supported": {"testing"},
    "rejected": {"testing"},
    "inconclusive": {"testing"},
}

_INDEX_CACHE: dict[str, tuple[tuple[int, int], HybridIndex, list[str]]] = {}
_LOCK = threading.Lock()


def item_out(m: MemoryItem) -> dict[str, Any]:
    return {
        "id": m.id,
        "kind": m.kind,
        "title": m.title,
        "body": m.body,
        "tags": m.tags,
        "links": m.links,
        "source_kind": m.source_kind,
        "source_id": m.source_id,
        "bookmarked": m.bookmarked,
        "visibility": m.visibility,
        "created_at": m.created_at,
        "updated_at": m.updated_at,
    }


def _visible(owner_id: str | None) -> Any:
    return or_(MemoryItem.owner_id == owner_id, MemoryItem.visibility == "public")


def list_items(
    s: Session, owner_id: str | None, *, kind: str | None = None, bookmarked: bool | None = None, limit: int = 100
) -> list[MemoryItem]:
    stmt = select(MemoryItem).where(_visible(owner_id))
    if kind:
        stmt = stmt.where(MemoryItem.kind == kind)
    if bookmarked is not None:
        stmt = stmt.where(MemoryItem.bookmarked.is_(bookmarked))
    return list(s.scalars(stmt.order_by(MemoryItem.updated_at.desc()).limit(min(limit, 500))))


def create_note(
    s: Session,
    owner_id: str | None,
    *,
    title: str,
    body: str,
    tags: list[str],
    links: list[dict[str, Any]],
    kind: str = "note",
) -> MemoryItem:
    if kind not in ("note", "bookmark", "discovery"):
        raise ValidationFailed("kind must be note, bookmark or discovery")
    item = MemoryItem(
        owner_id=owner_id,
        kind=kind,
        title=title,
        body=body,
        tags=sorted(set(tags)),
        links=links,
        bookmarked=kind == "bookmark",
    )
    s.add(item)
    s.flush()
    return item


def get_item(s: Session, item_id: str, owner_id: str | None, *, write: bool = False) -> MemoryItem:
    item = s.get(MemoryItem, item_id)
    if item is None or (item.owner_id != owner_id and (write or item.visibility != "public")):
        raise NotFound("memory item not found")
    return item


def search(
    s: Session, owner_id: str | None, query: str, *, kind: str | None = None, k: int = 20
) -> list[dict[str, Any]]:
    stmt = select(MemoryItem.id, MemoryItem.updated_at).where(_visible(owner_id))
    rows = s.execute(stmt).all()
    sig = (len(rows), max((r[1] for r in rows), default=0))
    key = owner_id or "anon"
    with _LOCK:
        cached = _INDEX_CACHE.get(key)
    if cached is None or cached[0] != sig:
        items = list(s.scalars(select(MemoryItem).where(_visible(owner_id)).order_by(MemoryItem.id)))
        docs = [f"{m.title}\n{m.title}\n{' '.join(m.tags or [])}\n{m.body}" for m in items]
        index = HybridIndex(docs)
        ids = [m.id for m in items]
        with _LOCK:
            _INDEX_CACHE[key] = (sig, index, ids)
    else:
        _, index, ids = cached
    hits = index.search(query, k * 3)
    out: list[dict[str, Any]] = []
    for h in hits:
        item = s.get(MemoryItem, ids[h.index])
        if item is None or (kind and item.kind != kind):
            continue
        out.append(
            {**item_out(item), "score": round(h.score, 4), "bm25": round(h.bm25, 4), "semantic": round(h.semantic, 4)}
        )
        if len(out) == k:
            break
    return out


# --------------------------------------------------------------------------- hypotheses
def hypothesis_out(s: Session, h: Hypothesis) -> dict[str, Any]:
    versions = s.scalars(
        select(HypothesisVersion).where(HypothesisVersion.hypothesis_id == h.id).order_by(HypothesisVersion.version)
    )
    return {
        "id": h.id,
        "title": h.title,
        "status": h.status,
        "current_version": h.current_version,
        "created_at": h.created_at,
        "updated_at": h.updated_at,
        "versions": [
            {
                "version": v.version,
                "statement": v.statement,
                "rationale": v.rationale,
                "status": v.status,
                "evidence": v.evidence,
                "created_at": v.created_at,
            }
            for v in versions
        ],
    }


def create_hypothesis(
    s: Session, owner_id: str | None, *, title: str, statement: str, rationale: str | None
) -> Hypothesis:
    h = Hypothesis(owner_id=owner_id, title=title, status="proposed", current_version=1)
    s.add(h)
    s.flush()
    s.add(
        HypothesisVersion(
            hypothesis_id=h.id,
            version=1,
            statement=statement,
            rationale=rationale,
            status="proposed",
            evidence=[],
            created_by=owner_id,
        )
    )
    s.add(
        MemoryItem(
            owner_id=owner_id,
            kind="hypothesis",
            title=title,
            body=statement,
            tags=["hypothesis", "proposed"],
            links=[{"type": "hypothesis", "id": h.id}],
            source_kind="hypothesis",
            source_id=h.id,
        )
    )
    s.flush()
    return h


def revise_hypothesis(
    s: Session,
    owner_id: str | None,
    hypothesis_id: str,
    *,
    status: str,
    statement: str | None,
    rationale: str | None,
    evidence: list[dict[str, Any]],
) -> Hypothesis:
    h = s.get(Hypothesis, hypothesis_id)
    if h is None:
        raise NotFound("hypothesis not found")
    if h.owner_id != owner_id:
        raise PermissionDenied("not your hypothesis")
    if status != h.status and status not in TRANSITIONS.get(h.status, set()):
        raise ValidationFailed(
            f"invalid transition {h.status} → {status}", details={"allowed": sorted(TRANSITIONS.get(h.status, set()))}
        )
    if status in ("supported", "rejected") and not evidence:
        raise ValidationFailed("supporting or rejecting a hypothesis requires linked evidence")
    last = s.scalar(
        select(HypothesisVersion)
        .where(HypothesisVersion.hypothesis_id == h.id)
        .order_by(HypothesisVersion.version.desc())
    )
    assert last is not None
    v = HypothesisVersion(
        hypothesis_id=h.id,
        version=last.version + 1,
        statement=statement or last.statement,
        rationale=rationale if rationale is not None else last.rationale,
        status=status,
        evidence=evidence,
        created_by=owner_id,
    )
    s.add(v)
    h.status = status
    h.current_version = v.version
    h.updated_at = now_ms()
    mem = s.scalar(select(MemoryItem).where(MemoryItem.source_kind == "hypothesis", MemoryItem.source_id == h.id))
    if mem is not None:
        mem.body = v.statement
        mem.tags = ["hypothesis", status]
    s.flush()
    return h
