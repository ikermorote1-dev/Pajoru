"""User CSV import for OHLCV data with explicit time-zone handling."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

from nexus.core.bars import Bars
from nexus.core.errors import ValidationFailed
from nexus.core.timeutil import epoch_to_ms

ALIASES: dict[str, tuple[str, ...]] = {
    "ts": ("ts", "time", "timestamp", "date", "datetime", "open_time", "opentime", "t"),
    "open": ("open", "o"),
    "high": ("high", "h"),
    "low": ("low", "l"),
    "close": ("close", "c", "price"),
    "volume": ("volume", "vol", "v", "base_volume"),
}
MAX_ROWS = 2_000_000


def _parse_time(raw: str, tz: ZoneInfo | None) -> int:
    text = raw.strip()
    try:
        return epoch_to_ms(float(text))
    except ValueError:
        pass
    text = text.replace("Z", "+00:00")
    if len(text) == 10 and text[4] == "-":
        text += "T00:00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationFailed(f"unparseable timestamp {raw!r}") from exc
    if dt.tzinfo is None:
        if tz is None:
            raise ValidationFailed(
                f"timestamp {raw!r} has no offset; pass source_timezone (e.g. 'UTC' or 'America/New_York')"
            )
        dt = dt.replace(tzinfo=tz)
    return int(dt.timestamp() * 1000)


def parse_ohlcv_csv(text: str, *, source_timezone: str | None = None) -> Bars:
    """Parse a CSV with a header row. Columns are matched case-insensitively by common aliases."""
    tz: ZoneInfo | None = None
    if source_timezone:
        try:
            tz = ZoneInfo(source_timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValidationFailed(f"unknown time zone {source_timezone!r}") from exc
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration as exc:
        raise ValidationFailed("empty CSV") from exc
    index: dict[str, int] = {}
    for field, names in ALIASES.items():
        for i, h in enumerate(header):
            if h in names:
                index[field] = i
                break
    missing = [f for f in ("ts", "open", "high", "low", "close") if f not in index]
    if missing:
        raise ValidationFailed(f"CSV is missing columns {missing}", details={"header": header})
    rows: list[tuple[int, float, float, float, float, float]] = []
    for line_no, row in enumerate(reader, start=2):
        if not row or not any(c.strip() for c in row):
            continue
        if len(rows) >= MAX_ROWS:
            raise ValidationFailed(f"CSV exceeds {MAX_ROWS} rows")
        try:
            rows.append(
                (
                    _parse_time(row[index["ts"]], tz),
                    float(row[index["open"]]),
                    float(row[index["high"]]),
                    float(row[index["low"]]),
                    float(row[index["close"]]),
                    float(row[index["volume"]])
                    if "volume" in index and row[index["volume"]].strip()
                    else 0.0,
                )
            )
        except (ValueError, IndexError) as exc:
            raise ValidationFailed(f"invalid value on line {line_no}: {exc}") from exc
    bars = Bars.from_rows(rows)
    if len(bars) and not np.all(np.isfinite(bars.close)):
        raise ValidationFailed("CSV contains non-finite close prices")
    return bars
