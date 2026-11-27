"""Read-only account integrations (System 06).

* **Hyperliquid** — public ``info`` endpoints by wallet address (``clearinghouseState``,
  ``portfolio``, ``userFillsByTime``). No keys, no signing: a public address is enough,
  and nothing here can place orders or move funds.
* **CSV statements** — exported trade history from any venue (e.g. a prop-firm dashboard).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from nexus.core.bars import FloatArray, IntArray
from nexus.core.errors import ProviderError, ValidationFailed
from nexus.data.providers.base import HttpClient
from nexus.data.providers.csv_import import _parse_time

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


@dataclass(frozen=True)
class Fill:
    external_id: str
    ts: int
    symbol: str
    side: str  # buy | sell
    qty: float
    price: float
    fee: float
    realized_pnl: float

    @property
    def notional(self) -> float:
        return abs(self.qty * self.price)


@dataclass(frozen=True)
class Position:
    symbol: str
    size: float
    entry_price: float | None
    position_value: float
    unrealized_pnl: float
    leverage: float | None
    liquidation_price: float | None
    margin_used: float


@dataclass(frozen=True)
class AccountState:
    account_value: float
    total_notional: float
    margin_used: float
    withdrawable: float
    positions: list[Position]
    as_of: int


def validate_address(address: str) -> str:
    if not ADDRESS_RE.fullmatch(address):
        raise ValidationFailed("invalid wallet address (expected 0x followed by 40 hex characters)")
    return address.lower()


def parse_clearinghouse(payload: Any) -> AccountState:
    try:
        ms = payload["marginSummary"]
        positions = []
        for ap in payload.get("assetPositions", []):
            p = ap["position"]
            lev = p.get("leverage") or {}
            positions.append(
                Position(
                    symbol=p["coin"],
                    size=float(p["szi"]),
                    entry_price=float(p["entryPx"]) if p.get("entryPx") else None,
                    position_value=float(p.get("positionValue", 0.0)),
                    unrealized_pnl=float(p.get("unrealizedPnl", 0.0)),
                    leverage=float(lev["value"]) if "value" in lev else None,
                    liquidation_price=float(p["liquidationPx"]) if p.get("liquidationPx") else None,
                    margin_used=float(p.get("marginUsed", 0.0)),
                )
            )
        return AccountState(
            account_value=float(ms["accountValue"]),
            total_notional=float(ms["totalNtlPos"]),
            margin_used=float(ms["totalMarginUsed"]),
            withdrawable=float(payload.get("withdrawable", 0.0)),
            positions=positions,
            as_of=int(payload.get("time", 0)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ProviderError("unexpected clearinghouseState payload") from exc


def parse_portfolio(payload: Any, period: str = "allTime") -> tuple[IntArray, FloatArray]:
    """Account value history for one period ('day', 'week', 'month', 'allTime', 'perp…')."""
    if not isinstance(payload, list):
        raise ProviderError("unexpected portfolio payload")
    for name, body in payload:
        if name == period:
            hist = body.get("accountValueHistory", [])
            ts = np.array([int(h[0]) for h in hist], dtype=np.int64)
            val = np.array([float(h[1]) for h in hist], dtype=np.float64)
            order = np.argsort(ts)
            return ts[order], val[order]
    raise ProviderError(f"portfolio period {period!r} not found")


def parse_fills(payload: Any) -> list[Fill]:
    if not isinstance(payload, list):
        raise ProviderError("unexpected fills payload")
    out = []
    try:
        for f in payload:
            out.append(
                Fill(
                    external_id=str(f.get("tid") or f.get("hash")),
                    ts=int(f["time"]),
                    symbol=str(f["coin"]),
                    side="buy" if f["side"] == "B" else "sell",
                    qty=float(f["sz"]),
                    price=float(f["px"]),
                    fee=float(f.get("fee", 0.0)),
                    realized_pnl=float(f.get("closedPnl", 0.0)),
                )
            )
    except (KeyError, TypeError, ValueError) as exc:
        raise ProviderError("unexpected fill record") from exc
    return out


class HyperliquidAccountClient:
    def __init__(self, api_url: str, http: HttpClient | None = None) -> None:
        self.url = api_url.rstrip("/") + "/info"
        self.http = http or HttpClient()

    def _info(self, body: dict[str, Any]) -> Any:
        resp = self.http.post(self.url, json=body)
        if resp.status_code != 200:
            raise ProviderError(f"Hyperliquid info {body['type']} returned HTTP {resp.status_code}")
        return resp.json()

    def state(self, address: str) -> AccountState:
        return parse_clearinghouse(self._info({"type": "clearinghouseState", "user": validate_address(address)}))

    def equity_history(self, address: str, period: str = "allTime") -> tuple[IntArray, FloatArray]:
        return parse_portfolio(self._info({"type": "portfolio", "user": validate_address(address)}), period)

    def fills(self, address: str, start_ms: int, end_ms: int) -> list[Fill]:
        addr = validate_address(address)
        out: list[Fill] = []
        cursor = start_ms
        for _ in range(50):  # the API returns at most 2000 fills per call
            page = parse_fills(
                self._info({"type": "userFillsByTime", "user": addr, "startTime": cursor, "endTime": end_ms})
            )
            if not page:
                break
            out.extend(page)
            nxt = max(f.ts for f in page) + 1
            if len(page) < 2000 or nxt > end_ms:
                break
            cursor = nxt
        return out


# --------------------------------------------------------------------------- CSV statements
STATEMENT_ALIASES = {
    "ts": ("time", "timestamp", "date", "datetime", "ts", "filled_at", "executed_at"),
    "symbol": ("symbol", "coin", "market", "instrument", "asset"),
    "side": ("side", "direction", "type"),
    "qty": ("qty", "quantity", "size", "sz", "amount"),
    "price": ("price", "px", "fill_price", "avg_price"),
    "fee": ("fee", "fees", "commission"),
    "realized_pnl": ("realized_pnl", "realizedpnl", "pnl", "closed_pnl", "closedpnl", "profit"),
    "id": ("id", "trade_id", "fill_id", "tid", "order_id"),
}


def parse_statement_csv(text: str, *, source_timezone: str | None = None) -> list[Fill]:
    tz = ZoneInfo(source_timezone) if source_timezone else None
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip().lower().replace(" ", "_") for h in next(reader)]
    except StopIteration as exc:
        raise ValidationFailed("empty statement") from exc
    idx: dict[str, int] = {}
    for field, names in STATEMENT_ALIASES.items():
        for i, h in enumerate(header):
            if h in names:
                idx[field] = i
                break
    missing = [f for f in ("ts", "symbol", "side", "qty", "price") if f not in idx]
    if missing:
        raise ValidationFailed(f"statement is missing columns {missing}", details={"header": header})
    fills: list[Fill] = []
    for line, row in enumerate(reader, start=2):
        if not row or not any(c.strip() for c in row):
            continue
        try:
            side_raw = row[idx["side"]].strip().lower()
            side = "buy" if side_raw in ("buy", "b", "long", "open long", "close short", "bid") else "sell"
            fills.append(
                Fill(
                    external_id=row[idx["id"]].strip() if "id" in idx else f"line-{line}",
                    ts=_parse_time(row[idx["ts"]], tz),
                    symbol=row[idx["symbol"]].strip(),
                    side=side,
                    qty=abs(float(row[idx["qty"]])),
                    price=float(row[idx["price"]]),
                    fee=abs(float(row[idx["fee"]])) if "fee" in idx and row[idx["fee"]].strip() else 0.0,
                    realized_pnl=float(row[idx["realized_pnl"]])
                    if "realized_pnl" in idx and row[idx["realized_pnl"]].strip()
                    else 0.0,
                )
            )
        except (ValueError, IndexError) as exc:
            raise ValidationFailed(f"invalid statement row on line {line}: {exc}") from exc
    if not fills:
        raise ValidationFailed("statement contains no fills")
    return sorted(fills, key=lambda f: f.ts)


def equity_from_fills(fills: list[Fill], starting_balance: float) -> tuple[IntArray, FloatArray]:
    """Realised equity after each fill: balance + cumulative (realised PnL − fees)."""
    ts = np.array([fills[0].ts - 1] + [f.ts for f in fills], dtype=np.int64)
    pnl = np.array([0.0] + [f.realized_pnl - f.fee for f in fills])
    return ts, starting_balance + np.cumsum(pnl)


def r_multiples(fills: list[Fill], risk_amount: float) -> list[float]:
    """Per closing fill realised PnL (net of fees) in units of the risk amount."""
    if risk_amount <= 0:
        raise ValidationFailed("risk_amount must be positive")
    return [(f.realized_pnl - f.fee) / risk_amount for f in fills if f.realized_pnl != 0]
