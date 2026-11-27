"""System 03 — Financial Time Machine endpoints (REST + WebSocket playback)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus.api.deps import ReadPrincipal, ResearchPrincipal, SessionDep, resolve_principal
from nexus.api.schemas import ERROR_RESPONSES
from nexus.core.errors import NexusError
from nexus.core.security import Scope
from nexus.core.timeutil import now_ms, to_ms
from nexus.db.models import ReplaySession
from nexus.timemachine import service

router = APIRouter(prefix="/timemachine", tags=["time-machine"], responses=ERROR_RESPONSES)


class SessionIn(BaseModel):
    name: str = Field(default="replay", max_length=200)
    series_ids: list[int] = Field(min_length=1, max_length=8)
    start: str
    end: str
    speed: float = Field(default=1.0, gt=0, le=1000)
    lookback: int = Field(default=300, ge=10, le=5000)


@router.post("/sessions", summary="Create a reproducible replay session")
def create(body: SessionIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    rs = service.create_session(
        s,
        principal.user_id,
        name=body.name,
        series_ids=body.series_ids,
        start=to_ms(body.start),
        end=to_ms(body.end),
        speed=body.speed,
        lookback=body.lookback,
    )
    return service.session_out(rs)


@router.get("/sessions", summary="Your replay sessions")
def list_sessions(principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    rows = s.scalars(
        select(ReplaySession)
        .where(ReplaySession.owner_id == principal.user_id)
        .order_by(ReplaySession.updated_at.desc())
        .limit(100)
    )
    return {"items": [service.session_out(r) for r in rows]}


@router.get("/sessions/{session_id}", summary="Replay session")
def get(session_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    return service.session_out(service.get_session_row(s, session_id, principal.user_id))


@router.get("/sessions/{session_id}/frame", summary="Point-in-time frame at a cursor")
def frame(
    session_id: str, principal: ResearchPrincipal, s: SessionDep, cursor: str | None = None, save: bool = False
) -> dict[str, Any]:
    rs = service.get_session_row(s, session_id, principal.user_id)
    c = to_ms(cursor) if cursor else rs.cursor_ts
    if save:
        rs.cursor_ts = c
    return service.frame(s, rs, c)


@router.get("/frame", summary="Point-in-time frame without saving a session (read scope)")
def ephemeral_frame(
    _: ReadPrincipal,
    s: SessionDep,
    start: str,
    end: str,
    cursor: str,
    series_ids: list[int] = Query(),
    lookback: int = Query(300, ge=10, le=5000),
) -> dict[str, Any]:
    return service.ephemeral_frame(s, series_ids, to_ms(start), to_ms(end), to_ms(cursor), lookback)


class NoteIn(BaseModel):
    cursor: str
    text: str = Field(min_length=1, max_length=5000)


@router.post("/sessions/{session_id}/notes", summary="Annotate the replay at a cursor")
def note(session_id: str, body: NoteIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    rs = service.get_session_row(s, session_id, principal.user_id)
    rs.notes = [*rs.notes, {"cursor": to_ms(body.cursor), "text": body.text, "created_at": now_ms()}]
    return service.session_out(rs)


class Period(BaseModel):
    start: str
    end: str
    label: str | None = Field(default=None, max_length=100)


class CompareIn(BaseModel):
    series_id: int
    periods: list[Period] = Field(min_length=2, max_length=8)


@router.post("/compare", summary="Compare historical periods on a common clock")
def compare(body: CompareIn, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    periods = [{"start": to_ms(p.start), "end": to_ms(p.end), "label": p.label} for p in body.periods]
    out: dict[str, Any] = service.compare_periods(s, body.series_id, periods).model_dump(mode="json")
    return out


@router.websocket("/sessions/{session_id}/ws")
async def playback(websocket: WebSocket, session_id: str) -> None:
    """Server-driven playback. Client messages: {"action": "play"|"pause"|"seek"|"speed", ...}.

    Authentication: session cookie or ``?api_key=nxk_…`` (browsers cannot set headers on WebSockets).
    """
    services = websocket.app.state.services
    await websocket.accept()
    try:
        principal = _ws_principal(websocket, services)
        principal.require(Scope.RESEARCH)
        with services.db.session() as s:
            rs = service.get_session_row(s, session_id, principal.user_id)
            cursor, start, end = rs.cursor_ts, rs.start_ts, rs.end_ts
            step = service.step_ms(s, rs)
            speed = rs.speed
    except NexusError as exc:
        await websocket.send_json({"type": "error", "code": exc.code, "message": exc.message})
        await websocket.close(code=4401)
        return
    playing = False

    async def send_frame() -> None:
        with services.db.session() as s:
            rs = service.get_session_row(s, session_id, principal.user_id)
            payload = service.frame(s, rs, cursor)
        await websocket.send_json({"type": "frame", "playing": playing, "speed": speed, **payload})

    await send_frame()
    try:
        while True:
            timeout = max(0.05, 1.0 / speed) if playing else None
            msg: dict[str, Any] | None = None
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
                msg = json.loads(raw)
            except TimeoutError:
                msg = None
            if msg is not None:
                action = msg.get("action")
                if action == "play":
                    playing = True
                elif action == "pause":
                    playing = False
                elif action == "seek":
                    cursor = max(start, min(end, to_ms(msg["cursor"])))
                elif action == "speed":
                    speed = max(0.1, min(1000.0, float(msg.get("speed", 1.0))))
                elif action == "step":
                    cursor = max(start, min(end, cursor + int(msg.get("bars", 1)) * step))
                else:
                    await websocket.send_json({"type": "error", "code": "bad_action", "message": str(action)})
                    continue
                await send_frame()
            elif playing:
                if cursor >= end:
                    playing = False
                    await websocket.send_json({"type": "end", "cursor": cursor})
                    continue
                cursor = min(end, cursor + step)
                await send_frame()
    except WebSocketDisconnect:
        return
    finally:
        with contextlib.suppress(Exception), services.db.session() as s:
            rs = s.get(ReplaySession, session_id)
            if rs is not None:
                rs.cursor_ts = cursor


def _ws_principal(websocket: WebSocket, services: Any) -> Any:
    key = websocket.query_params.get("api_key")

    class _Req:  # minimal adapter so the HTTP resolver can be reused
        def __init__(self) -> None:
            self.headers = {"authorization": f"Bearer {key}"} if key else {}
            self.cookies = websocket.cookies
            self.method = "GET"
            self.state = type("S", (), {})()

    return resolve_principal(_Req(), services)  # type: ignore[arg-type]
