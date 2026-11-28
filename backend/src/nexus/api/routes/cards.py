"""Published Trader Cards: public read by link, listed and deleted by their owner."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from nexus.api.deps import ResearchPrincipal, SessionDep
from nexus.api.schemas import ERROR_RESPONSES
from nexus.core.errors import NotFound
from nexus.core.security import Role
from nexus.db.models import TraderCard

router = APIRouter(prefix="/cards", tags=["trader-cards"], responses=ERROR_RESPONSES)


def _view(row: TraderCard) -> dict[str, Any]:
    return {"id": row.id, "created_at": row.created_at, "environment": row.environment, "card": row.payload}


@router.get("/{card_id}", summary="A published Trader Card (public: anyone with the link)")
def get_card(card_id: str, s: SessionDep) -> dict[str, Any]:
    row = s.get(TraderCard, card_id)
    if row is None:
        raise NotFound("no published card with this id")
    return _view(row)


@router.get("", summary="Your published Trader Cards")
def my_cards(principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    rows = s.scalars(
        select(TraderCard).where(TraderCard.owner_id == principal.user_id).order_by(TraderCard.created_at.desc())
    ).all()
    return {"items": [{"id": r.id, "created_at": r.created_at, "environment": r.environment} for r in rows]}


@router.delete("/{card_id}", summary="Unpublish one of your Trader Cards")
def delete_card(card_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, bool]:
    row = s.get(TraderCard, card_id)
    if row is None or (row.owner_id != principal.user_id and principal.role != Role.ADMIN):
        raise NotFound("no published card of yours with this id")
    s.delete(row)
    return {"deleted": True}
