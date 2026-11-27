"""Point-in-time data access (ARCHITECTURE §6.5, risk R01).

``PointInTimeView`` is the only data path for the Time Machine and the Quant Lab.
Requests for data after the cursor raise :class:`LookAheadError` instead of being
silently clipped, so leakage bugs surface as failures, not as good backtests.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from nexus.core.bars import Bars
from nexus.core.errors import LookAheadError
from nexus.data.providers.base import Funding
from nexus.data.registry import load_bars, load_funding
from nexus.db.models import Event


@dataclass(frozen=True)
class PointInTimeView:
    session: Session
    as_of: int

    def _guard(self, end_ms: int | None) -> int:
        if end_ms is not None and end_ms > self.as_of:
            raise LookAheadError(
                "requested data beyond the point-in-time cursor",
                details={"as_of": self.as_of, "requested_end": end_ms},
            )
        return self.as_of if end_ms is None else end_ms

    def bars(self, series_id: int, start_ms: int | None = None, end_ms: int | None = None) -> Bars:
        return load_bars(self.session, series_id, start_ms, self._guard(end_ms))

    def recent_bars(self, series_id: int, lookback: int) -> Bars:
        """The last ``lookback`` bars whose open time is ≤ the cursor."""
        return load_bars(self.session, series_id, None, self.as_of, limit=lookback)

    def funding(self, series_id: int, start_ms: int | None = None, end_ms: int | None = None) -> Funding:
        return load_funding(self.session, series_id, start_ms, self._guard(end_ms))

    def events(self, start_ms: int | None = None, *, include_upcoming_scheduled: bool = True) -> list[Event]:
        """Events known at the cursor.

        * Past events whose ``known_at ≤ as_of``.
        * Scheduled future events (e.g. a halving predictable from block height) are
          included as *upcoming* only if their announcement (``known_at``) precedes the cursor.
        """
        stmt = select(Event).where(Event.known_at <= self.as_of)
        if not include_upcoming_scheduled:
            stmt = stmt.where(Event.occurs_at <= self.as_of)
        else:
            stmt = stmt.where(or_(Event.occurs_at <= self.as_of, Event.scheduled.is_(True)))
        if start_ms is not None:
            stmt = stmt.where(Event.occurs_at >= start_ms)
        return list(self.session.scalars(stmt.order_by(Event.occurs_at)))
