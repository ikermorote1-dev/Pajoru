"""Time handling. The engine uses UTC epoch milliseconds everywhere (ADR-003)."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime

from nexus.core.errors import ValidationFailed

MINUTE_MS = 60_000
HOUR_MS = 3_600_000
DAY_MS = 86_400_000
YEAR_MS = 365 * DAY_MS  # crypto perpetuals trade 24/7

RESOLUTIONS: dict[str, int] = {
    "1m": MINUTE_MS,
    "5m": 5 * MINUTE_MS,
    "15m": 15 * MINUTE_MS,
    "30m": 30 * MINUTE_MS,
    "1h": HOUR_MS,
    "4h": 4 * HOUR_MS,
    "1d": DAY_MS,
}


def resolution_ms(resolution: str) -> int:
    try:
        return RESOLUTIONS[resolution]
    except KeyError as exc:
        raise ValidationFailed(
            f"unsupported resolution {resolution!r}", details={"supported": sorted(RESOLUTIONS)}
        ) from exc


def periods_per_year(resolution: str) -> float:
    """Number of bars per year for a 24/7 market."""
    return YEAR_MS / resolution_ms(resolution)


def now_ms() -> int:
    return int(time.time() * 1000)


def to_ms(value: int | float | str | datetime) -> int:
    """Convert an epoch (s, ms or µs), ISO-8601 string or aware datetime to epoch ms.

    Naive datetimes and ISO strings without offset are rejected: ambiguous time
    zones are a classic source of research errors.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValidationFailed("naive datetime is not allowed; attach a time zone")
        return int(value.timestamp() * 1000)
    if isinstance(value, int | float):
        return epoch_to_ms(float(value))
    text = value.strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return epoch_to_ms(float(text))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        text = text + "T00:00:00+00:00"
    text = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationFailed(f"unparseable timestamp {value!r}") from exc
    if parsed.tzinfo is None:
        raise ValidationFailed(f"timestamp {value!r} has no time zone offset")
    return int(parsed.timestamp() * 1000)


def epoch_to_ms(value: float) -> int:
    """Infer the unit of a numeric epoch by magnitude (s, ms or µs) and return ms.

    Valid for dates between 1973 and 2286, which covers all market data.
    """
    magnitude = abs(value)
    if magnitude < 1e11:  # seconds
        return round(value * 1000)
    if magnitude < 1e14:  # milliseconds
        return round(value)
    if magnitude < 1e17:  # microseconds (e.g. Binance spot archive since 2025)
        return round(value / 1000)
    return round(value / 1_000_000)  # nanoseconds


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat().replace("+00:00", "Z")


def from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


def floor_ms(ts: int, step: int) -> int:
    return ts - (ts % step)


def month_starts(start_ms: int, end_ms: int) -> list[tuple[int, int]]:
    """Return (year, month) pairs covering [start_ms, end_ms]."""
    start = from_ms(start_ms)
    end = from_ms(end_ms)
    out: list[tuple[int, int]] = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out
