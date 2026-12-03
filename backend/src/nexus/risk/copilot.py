"""Risk Copilot: the live probability that a MyFundedPerps account touches its loss floor before the daily reset.

State, per API key, kept in memory while a client is watching (dropped after two minutes without a request):

* the account's risk snapshot (equity, daily-loss floor, drawdown floor) from the REST API, re-read every 20 s;
* open positions and working orders (stops and targets), re-read when the account stream reports a change,
  or every 20 s when the stream is not available;
* prices from the public Hyperliquid feed every few seconds; equity between two snapshots is the snapshot
  plus the move of each position since then (labelled ``estimated``);
* 1-minute history for each market (three days, refreshed every five minutes) for the breach engine.

Every MyFundedPerps request is a GET. The key is held in memory for the session only and never logged.
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import numpy as np

from nexus.core.epistemics import MethodCard, Status, register
from nexus.core.errors import ValidationFailed
from nexus.core.timeutil import now_ms
from nexus.risk.breach import Account, History, Model, OpenPosition, contributions, loss_at_stop, max_size, simulate
from nexus.risk.mfp_api import MfpClient, environment_for
from nexus.risk.mfp_stream import release_stream, shared_stream

NY = ZoneInfo("America/New_York")
SESSION_TTL_S = 120.0
ACCOUNT_TTL_S = 20.0
MIDS_TTL_S = 4.0
HISTORY_TTL_S = 300.0
CONTRIB_TTL_S = 60.0
HISTORY_MIN = 3 * 1440
# MyFundedPerps symbol → Hyperliquid coin where they differ; every mapping is checked against the quote
ALIASES = {
    "XAU": "xyz:GOLD",
    "XAG": "xyz:SILVER",
    "XPT": "xyz:PLATINUM",
    "XPD": "xyz:PALLADIUM",
    "SAMSUNG": "xyz:SMSN",
    "SKHYNIX": "xyz:SKHY",
}

COPILOT = register(
    MethodCard(
        id="risk.copilot",
        name="Risk Copilot: probability of touching the loss floor before the daily reset",
        system="risk_intelligence",
        status=Status.SIMULATED,
        summary="Filtered historical simulation on 1-minute returns (EWMA volatility, stationary block bootstrap of "
        "joint standardised returns), stops and targets checked every minute with a Brownian-bridge correction, "
        "equity checked against the effective floor every minute with the same correction; common random numbers "
        "for per-position contributions and the size solver. Calibrated out of sample on 18 months of Binance "
        "1-minute data (see the calibration report).",
        assumptions=(
            "The next hours resemble the last three days, rescaled by the current volatility.",
            "Stops fill at their price less a slippage allowance; targets fill at their price.",
            "Positions are held until a stop or target closes them; no new trades before the reset.",
        ),
        limitations=(
            "Gaps larger than anything in the look-back window are not represented.",
            "Prices come from Hyperliquid; MyFundedPerps marks can differ slightly.",
            "The calibration study covers six crypto perpetuals; stocks, metals and FX are not in it.",
            "No liquidation or margin-call modelling.",
        ),
        references=(
            "Barone-Adesi, Giannopoulos & Vosper (1999), VaR without correlations for portfolios of derivative "
            "securities (filtered historical simulation)",
            "Politis & Romano (1994), The stationary bootstrap",
            "Beaglehole, Dybvig & Zhou (1997), Going to extremes: correcting simulation bias in exotic option "
            "valuation (Brownian-bridge correction)",
        ),
    )
)

_MAPPING: dict[str, str] = {}  # MyFundedPerps market_id → Hyperliquid coin (validated)
_MAPPING_LOCK = threading.Lock()


def minutes_to_reset(now_ms_: int | None = None) -> tuple[int, int]:
    now = datetime.fromtimestamp((now_ms_ if now_ms_ is not None else now_ms()) / 1000, tz=UTC).astimezone(NY)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    # timestamps, not aware-datetime subtraction: with the same tzinfo Python subtracts wall clocks, which is
    # an hour off on the days New York changes between EST and EDT
    return max(1, int((nxt.timestamp() - now.timestamp()) // 60)), int(nxt.timestamp() * 1000)


def hl_candidates(market: dict[str, Any]) -> list[str]:
    sym = str(market.get("symbol") or "")
    if market.get("provider") == "hyperliquid" and market.get("coin"):
        return [str(market["coin"])]
    out = [ALIASES.get(sym), sym, f"k{sym[4:]}" if sym.startswith("1000") else None, f"xyz:{sym}"]
    return [c for c in out if c]


class HyperliquidFeed:
    """Public prices and 1-minute candles (no key)."""

    def __init__(self, api_url: str = "https://api.hyperliquid.xyz", http: Any = None) -> None:
        self.url = api_url.rstrip("/") + "/info"
        self._http = http

    @property
    def http(self) -> Any:
        # created on first use: the route builds a feed per request, but only a new session ever uses it
        if self._http is None:
            from nexus.data.providers.base import HttpClient

            self._http = HttpClient()
        return self._http

    def close(self) -> None:
        if self._http is not None and hasattr(self._http, "close"):
            self._http.close()

    def mids(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for body in ({"type": "allMids"}, {"type": "allMids", "dex": "xyz"}):
            r = self.http.post(self.url, json=body)
            if r.status_code == 200 and isinstance(r.json(), dict):
                out.update({k: float(v) for k, v in r.json().items()})
        return out

    def minutes(self, coin: str, start_ms: int, end_ms: int) -> tuple[np.ndarray, np.ndarray]:
        r = self.http.post(
            self.url,
            json={
                "type": "candleSnapshot",
                "req": {"coin": coin, "interval": "1m", "startTime": start_ms, "endTime": end_ms},
            },
        )
        rows = r.json() if r.status_code == 200 else []
        rows = [c for c in rows if int(c["T"]) < now_ms()] if isinstance(rows, list) else []
        return np.array([int(c["t"]) for c in rows], dtype=np.int64), np.array([float(c["c"]) for c in rows])


class CopilotSession:
    def __init__(self, api_key: str, account_id: str | None, feed: HyperliquidFeed, use_stream: bool) -> None:
        self.client = MfpClient(api_key)
        self.environment = environment_for(api_key)[0]
        self.feed = feed
        self.lock = threading.Lock()
        self.touched = time.monotonic()
        try:
            accounts = self.client.accounts()
            active = [a for a in accounts if a.get("status") == "active"] or accounts
            if account_id is None:
                if not active:
                    raise ValidationFailed("this key reaches no account")
                account_id = str(active[0]["id"])
            elif account_id not in {str(a.get("id")) for a in accounts}:
                raise ValidationFailed("this key does not reach that account")
        except BaseException:
            self.client.close()
            raise
        self.account_id = account_id
        self.account: dict[str, Any] = {}
        self.account_at = 0.0
        self.account_mids: dict[str, float] = {}
        self.positions: list[dict[str, Any]] = []
        self.orders: list[dict[str, Any]] = []
        self.book_at = 0.0
        self.book_version = -1
        self.mids_cache: dict[str, float] = {}
        self.mids_at = 0.0
        self.history: dict[str, tuple[float, np.ndarray, np.ndarray]] = {}
        self.markets: dict[str, dict[str, Any]] = {}
        self.contrib: tuple[float, tuple[Any, ...], list[float]] | None = None
        self.reread: dict[str, bool] = {"account": False, "book": False}
        self.quotes: dict[str, tuple[float, float]] = {}
        # the demo replays a recording: there is no account to stream
        self.stream = shared_stream(api_key, self.environment) if (use_stream and not self.client.demo) else None

    def close(self) -> None:
        if self.stream:
            release_stream(self.stream)
        self.client.close()
        if hasattr(self.feed, "close"):
            self.feed.close()

    # ------------------------------------------------------------------ inputs
    def mids(self) -> dict[str, float]:
        if time.monotonic() - self.mids_at > MIDS_TTL_S:
            self.mids_cache, self.mids_at = self.feed.mids(), time.monotonic()
        return self.mids_cache

    def quote_mid(self, market_id: str) -> float:
        """MyFundedPerps' own mid for a market (GET), cached for 20 s."""
        from urllib.parse import quote

        cached = self.quotes.get(market_id)
        if cached is None or time.monotonic() - cached[0] > ACCOUNT_TTL_S:
            mid = float(self.client.get_page(f"/v1/markets/{quote(market_id, safe='')}/quote")["data"]["mid"])
            cached = (time.monotonic(), mid)
            self.quotes[market_id] = cached
        return cached[1]

    def coin_for(self, market_id: str) -> str:
        with _MAPPING_LOCK:
            if market_id in _MAPPING:
                return _MAPPING[market_id]
        if not self.markets:
            self.markets = {m["market_id"]: m for m in self.client.markets()}
        market = self.markets.get(market_id)
        if market is None:
            raise ValidationFailed(f"unknown market {market_id}")
        mids = self.mids()
        if getattr(self.client, "demo", False):
            # the demo recording has no MyFundedPerps quotes; its prices are the live public feed anyway
            for coin in hl_candidates(market):
                if coin in mids:
                    with _MAPPING_LOCK:
                        _MAPPING[market_id] = coin
                    return coin
            raise ValidationFailed(f"no public price feed for {market.get('symbol')}")
        mid = self.quote_mid(market_id)
        for coin in hl_candidates(market):
            if coin in mids and 0.97 <= mids[coin] / mid <= 1.03:
                with _MAPPING_LOCK:
                    _MAPPING[market_id] = coin
                return coin
        raise ValidationFailed(f"no public price feed within 3 % of MyFundedPerps for {market.get('symbol')}")

    def refresh(self) -> list[str]:
        notes: list[str] = []
        now = time.monotonic()
        version = self.stream.version if self.stream else 0
        live = bool(self.stream and self.stream.state == "live")
        self.reread = {"account": False, "book": False}
        stream_changed = live and version != self.book_version
        # a change on the stream (fill, new or closed position) re-reads the account too, so the equity
        # snapshot and the positions it is moved from always come from the same moment
        if now - self.account_at > ACCOUNT_TTL_S or (stream_changed and self.book_version >= 0):
            self.account = self.client.account(self.account_id)
            self.account_at = now
            self.account_mids = dict(self.mids())
            self.reread["account"] = True
        stale_book = stream_changed or (not live and now - self.book_at > ACCOUNT_TTL_S)
        if stale_book or self.book_version < 0:
            self.positions = self.client.positions(self.account_id)
            self.orders = (
                self.client.get_page(
                    f"/v1/orders?{urlencode({'account_id': self.account_id, 'status': 'working'})}"
                ).get("data")
                or []
            )
            self.book_at, self.book_version = now, version
            self.reread["book"] = True
        if not live:
            notes.append("account stream not live: positions and orders are re-read every 20 s")
        return notes

    def closes(self, coins: list[str]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        out = {}
        end = now_ms()
        for coin in coins:
            cached = self.history.get(coin)
            if cached is None or time.monotonic() - cached[0] > HISTORY_TTL_S:
                ts, c = self.feed.minutes(coin, end - HISTORY_MIN * 60_000, end)
                if len(ts) < 600:
                    raise ValidationFailed(f"too little 1-minute history for {coin}")
                cached = (time.monotonic(), ts, c)
                self.history[coin] = cached
            out[coin] = (cached[1], cached[2])
        return out


def stop_through(orders: list[dict[str, Any]], market_id: str, side: int, price: float) -> float | None:
    """A working stop the price has already crossed (it fills at the next mark); None if there is none."""
    crossed = [
        float(o["trigger_price"])
        for o in orders
        if o.get("market_id") == market_id
        and o.get("reduce_only")
        and o.get("trigger_price") is not None
        and (o.get("bracket_role") == "stop_loss" or o.get("type") in ("stop_market", "stop_limit"))
        and (float(o["trigger_price"]) - price) * side >= 0
    ]
    return (min(crossed) if side > 0 else max(crossed)) if crossed else None


def _levels(orders: list[dict[str, Any]], market_id: str, side: int, price: float) -> tuple[float | None, float | None]:
    """Nearest working reduce-only stop below (long) / above (short) and target on the other side."""
    stops, takes = [], []
    for o in orders:
        if o.get("market_id") != market_id or not o.get("reduce_only") or o.get("trigger_price") is None:
            continue
        px = float(o["trigger_price"])
        role = o.get("bracket_role") or (
            "stop_loss" if o.get("type") in ("stop_market", "stop_limit") else "take_profit"
        )
        if role == "stop_loss" and (px - price) * side < 0:
            stops.append(px)
        elif role == "take_profit" and (px - price) * side > 0:
            takes.append(px)
    stop = (max(stops) if side > 0 else min(stops)) if stops else None
    take = (min(takes) if side > 0 else max(takes)) if takes else None
    return stop, take


_SESSIONS: dict[str, CopilotSession] = {}
_SESSIONS_LOCK = threading.Lock()


_REAPER: list[threading.Thread] = []  # started once, with the first session


def _evict_idle() -> None:
    with _SESSIONS_LOCK:
        idle = [k for k, s in _SESSIONS.items() if time.monotonic() - s.touched > SESSION_TTL_S]
        stale = [_SESSIONS.pop(k) for k in idle]
    for s in stale:
        s.close()


def _reap_forever() -> None:
    while True:
        time.sleep(SESSION_TTL_S / 4)
        _evict_idle()


def _session(api_key: str, account_id: str | None, feed: HyperliquidFeed, use_stream: bool) -> CopilotSession:
    sid = hashlib.sha256(f"{api_key}|{account_id}".encode()).hexdigest()
    _evict_idle()
    with _SESSIONS_LOCK:
        found = _SESSIONS.get(sid)
        if found is not None:
            found.touched = time.monotonic()
            return found
    # built outside the lock: it calls the MyFundedPerps API, which must not hold up every other session
    fresh = CopilotSession(api_key, account_id, feed, use_stream)
    with _SESSIONS_LOCK:
        sess = _SESSIONS.setdefault(sid, fresh)
        sess.touched = time.monotonic()
        if not _REAPER:  # idle sessions (key in memory, open stream) go away even with no later request
            _REAPER.append(threading.Thread(target=_reap_forever, name="copilot-reaper", daemon=True))
            _REAPER[0].start()
    if sess is not fresh:  # another request built the same session meanwhile
        fresh.close()
    return sess


def reset_sessions() -> None:
    with _SESSIONS_LOCK:
        for s in _SESSIONS.values():
            s.close()
        _SESSIONS.clear()
    with _MAPPING_LOCK:
        _MAPPING.clear()


def view(
    api_key: str,
    account_id: str | None = None,
    *,
    order: dict[str, Any] | None = None,
    target: float = 0.05,
    feed: HyperliquidFeed | None = None,
    use_stream: bool = True,
    model: Model | None = None,
) -> dict[str, Any]:
    model = model or Model(n_paths=2000, seed=0)
    started = time.perf_counter()
    trace: list[dict[str, Any]] = []
    last = [started]

    def mark(step: str, detail: str) -> None:
        now = time.perf_counter()
        trace.append(
            {
                "step": step,
                "ms": round((now - last[0]) * 1000, 1),
                "at_ms": round((now - started) * 1000, 1),
                "detail": detail,
            }
        )
        last[0] = now

    sess = _session(api_key, account_id, feed or HyperliquidFeed(), use_stream)
    mark("session", "existing session" if sess.account_at else "new session: key checked, account found")
    with sess.lock:
        notes = sess.refresh()
        mark(
            "read",
            ", ".join(
                [
                    "account re-read (GET)" if sess.reread["account"] else "account snapshot cached",
                    "positions and orders re-read (GET)" if sess.reread["book"] else "positions and orders cached",
                ]
            ),
        )
        risk = sess.account.get("risk") or {}
        if not risk.get("marks_complete", True) or risk.get("equity") is None:
            raise ValidationFailed("MyFundedPerps has no complete marks for this account right now; try again shortly")
        mids = sess.mids()
        mark("prices", f"{len(mids)} public mids")
        held: list[tuple[dict[str, Any], str]] = []
        unpriced: list[tuple[dict[str, Any], str]] = []
        for p in sess.positions:
            try:
                held.append((p, sess.coin_for(p["market_id"])))
            except ValidationFailed as exc:
                unpriced.append((p, exc.message))
        cand_coin = sess.coin_for(order["market_id"]) if order else None
        coins = sorted({c for _, c in held} | ({cand_coin} if cand_coin else set()))
        mark(
            "map",
            f"{len(coins)} markets matched to a feed within 3 % of the quote"
            + (f"; {len(unpriced)} without a feed" if unpriced else ""),
        )
        positions: list[OpenPosition] = []
        rows: list[dict[str, Any]] = []
        drift = 0.0
        pending_cost = 0.0  # stops already crossed: closing at the current price costs slippage and commission
        for p, coin in held:
            side = 1 if p["side"] == "long" else -1
            price = float(mids.get(coin) or p["entry_price"])
            then = sess.account_mids.get(coin, price)
            drift += side * float(p["size"]) * (price - then)
            stop, take = _levels(sess.orders, p["market_id"], side, price)
            through = stop_through(sess.orders, p["market_id"], side, price) if stop is None else None
            pos = OpenPosition(coin, side, float(p["size"]), price, stop, take)
            if through is None:
                positions.append(pos)
            else:
                pending_cost += float(p["size"]) * price * (model.stop_slippage_bps / 1e4 + model.commission_rate)
            rows.append(
                {
                    "market_id": p["market_id"],
                    "symbol": p.get("symbol"),
                    "feed": coin,
                    "side": p["side"],
                    "size": float(p["size"]),
                    "entry": float(p["entry_price"]),
                    "price": price,
                    "unrealized": round(side * float(p["size"]) * (price - float(p["entry_price"])), 2),
                    "stop": stop if through is None else through,
                    "stop_status": "working" if stop is not None else "crossed" if through is not None else "none",
                    "take": take,
                    "loss_at_stop": None
                    if stop is None
                    else round(loss_at_stop(pos, model.stop_slippage_bps / 1e4, model.commission_rate), 2),
                }
            )
        # positions without a public price feed cannot be simulated: with a stop, assume it fills (conservative);
        # without one, the loss is unbounded and the probability is only a lower bound
        complete = True
        for p, reason in unpriced:
            side = 1 if p["side"] == "long" else -1
            price = sess.quote_mid(p["market_id"])
            stop, take = _levels(sess.orders, p["market_id"], side, price)
            pos = OpenPosition(p["market_id"], side, float(p["size"]), price, stop, take)
            if stop is not None:
                pending_cost += loss_at_stop(pos, model.stop_slippage_bps / 1e4, model.commission_rate)
                notes.append(f"{p.get('symbol')}: {reason}; its stop is assumed to fill (conservative)")
            else:
                complete = False
                notes.append(f"{p.get('symbol')}: {reason} and no stop; the probability is a lower bound")
            rows.append(
                {
                    "market_id": p["market_id"],
                    "symbol": p.get("symbol"),
                    "feed": None,
                    "side": p["side"],
                    "size": float(p["size"]),
                    "entry": float(p["entry_price"]),
                    "price": price,
                    "unrealized": round(side * float(p["size"]) * (price - float(p["entry_price"])), 2),
                    "stop": stop,
                    "stop_status": "unpriced",
                    "take": take,
                    "loss_at_stop": None
                    if stop is None
                    else round(loss_at_stop(pos, model.stop_slippage_bps / 1e4, model.commission_rate), 2),
                    "p_stop": None,
                    "p_take": None,
                    "contribution": None,
                }
            )
        equity_snapshot = float(risk["equity"])
        equity = equity_snapshot + drift - pending_cost
        for r in rows:
            if r["stop_status"] == "crossed":
                notes.append(
                    f"{r['symbol']}: price is through its stop at {r['stop']}; treated as closed at the current price"
                )
        minutes, reset_at = minutes_to_reset()
        acct = Account(
            equity=equity,
            daily_floor=risk.get("daily_loss_floor"),
            drawdown_floor=risk.get("max_drawdown_floor"),
            minutes=minutes,
        )
        hist = History.from_closes(sess.closes(coins), halflife_min=model.halflife_min) if coins else None
        mark(
            "history",
            "no positions" if hist is None else f"{len(coins)} markets × {len(hist.z)} aligned minutes, EWMA filtered",
        )
        result = simulate(hist, positions, acct, model) if hist else simulate(_empty_history(), [], acct, model)
        mark("simulate", f"{model.n_paths} paths × {minutes} minutes, floor {result['floor']:,.0f}")
        key = tuple((p.market, p.side, p.size, p.stop, p.take) for p in positions)
        if (
            positions
            and hist
            and (sess.contrib is None or sess.contrib[1] != key or time.monotonic() - sess.contrib[0] > CONTRIB_TTL_S)
        ):
            sess.contrib = (time.monotonic(), key, contributions(hist, positions, acct, replace(model, n_paths=1000)))
            mark("contributions", f"{len(positions)} reruns without one position each")
        elif positions:
            mark("contributions", "cached (same positions, under 60 s old)")
        contrib = sess.contrib[2] if sess.contrib and sess.contrib[1] == key else [None] * len(positions)
        simulated_rows = [r for r in rows if r["stop_status"] not in ("crossed", "unpriced")]
        for row, extra, c in zip(simulated_rows, result.get("positions", []), contrib, strict=False):
            row.update({"p_stop": extra["p_stop"], "p_take": extra["p_take"], "contribution": c})
        for row in rows:
            if row["stop_status"] == "crossed":
                row.update({"p_stop": 1.0, "p_take": 0.0, "contribution": None})
        floor, binding = acct.floor()
        slip = model.stop_slippage_bps / 1e4
        unprotected = [r["symbol"] for r in rows if r["stop"] is None and r["stop_status"] in ("none", "unpriced")]
        at_stops = None
        if positions and not unprotected:
            at_stops = equity - sum(
                loss_at_stop(p, slip, model.commission_rate) for p in positions
            )  # crossed: in equity
        what_if = None
        if order and hist and cand_coin:
            what_if = _what_if(hist, positions, acct, model, order, cand_coin, mids, target)
            mark("what-if", "bisection on size with common random numbers")
        if not sess.markets:
            sess.markets = {m["market_id"]: m for m in sess.client.markets()}
        stream = sess.stream.status() if sess.stream else {"state": "disabled", "reason": None, "events": []}
        acc = sess.account
        return {
            "status": "simulated",
            "method_id": COPILOT.id,
            "environment": sess.environment,
            "account": {
                "id": sess.account_id,
                "number": acc.get("account_number"),
                "equity": round(equity, 2),
                "equity_snapshot": round(equity_snapshot, 2),
                "equity_status": "observed" if abs(drift) < 0.005 else "estimated",
                "equity_snapshot_age_s": round(time.monotonic() - sess.account_at, 1),
                "daily_floor": risk.get("daily_loss_floor"),
                "drawdown_floor": risk.get("max_drawdown_floor"),
                "floor": floor,
                "binding": binding,
                "room": round(equity - floor, 2),
                "minutes_to_reset": minutes,
                "reset_at": reset_at,
            },
            "breach": {
                "p": result["p_breach"],
                "complete": complete,
                "se": result.get("se", 0.0),
                "p_hard": result.get("p_hard"),
                "median_minutes_to_breach": result.get("median_minutes_to_breach"),
                "end_equity": result.get("end_equity"),
                "fan": result.get("fan", []),
                "end_histogram": result.get("end_histogram"),
                "n_paths": model.n_paths,
            },
            "stops": {
                "unprotected": unprotected,
                "equity_if_all_stops_fill": None if at_stops is None else round(at_stops, 2),
                "stops_keep_you_above_floor": None if at_stops is None else bool(at_stops > floor),
            },
            "positions": rows,
            "what_if": what_if,
            "markets": sorted(
                ({"market_id": k, "symbol": m.get("symbol")} for k, m in sess.markets.items()),
                key=lambda m: str(m["symbol"]),
            ),
            "stream": stream,
            "rate_warning": sess.client.rate_warning(),
            "demo_recorded_at": sess.client.recorded_at,
            "data": {
                "prices": "Hyperliquid public feed (mid)",
                "history_minutes": None if hist is None else len(hist.z),
                "minute_volatility": {} if hist is None else {m: round(v, 6) for m, v in hist.minute_vol().items()},
            },
            "correlation": _correlation(hist, rows),
            "trace": trace,
            "notes": notes,
            "computed_at": now_ms(),
            "refresh_after_ms": 5000,
        }


def _correlation(hist: History | None, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Correlation of the positions' 1-minute standardised returns (the dependence the simulation uses)."""
    if hist is None or not rows:
        return None
    feeds = list(dict.fromkeys(r["feed"] for r in rows if r["feed"] is not None))
    if not feeds:
        return None
    idx = [hist.index(f) for f in feeds]
    sub = hist.corr[np.ix_(idx, idx)]
    labels = [next(r["symbol"] for r in rows if r["feed"] == f) for f in feeds]
    return {"markets": labels, "matrix": [[round(float(x), 3) for x in row] for row in sub]}


def _what_if(
    hist: History,
    positions: list[OpenPosition],
    acct: Account,
    model: Model,
    order: dict[str, Any],
    coin: str,
    mids: dict[str, float],
    target: float,
) -> dict[str, Any]:
    side = 1 if order.get("side") == "buy" else -1
    price = float(mids.get(coin) or 0)
    if price <= 0:
        raise ValidationFailed("no current price for this market")
    stop = order.get("stop")
    if stop is None and order.get("stop_pct"):
        stop = price * (1 - side * float(order["stop_pct"]) / 100)
    take = order.get("take")
    cand = OpenPosition(
        coin,
        side,
        float(order.get("size") or 1.0),
        price,
        None if stop is None else float(stop),
        None if take is None else float(take),
    )
    cand.validate()
    m = replace(model, n_paths=1200)
    p_with = simulate(hist, [*positions, cand], acct, m)["p_breach"] if order.get("size") else None
    if order.get("lazy_max") and p_with is not None and p_with <= target:
        # the pre-trade gate only needs the largest safe size when the order is over the limit
        p_without = simulate(hist, positions, acct, m)["p_breach"] if positions else 0.0
        solved: dict[str, Any] = {
            "p_without": p_without,
            "size": None,
            "p_breach": None,
            "reason": "the order is under the limit",
        }
    else:
        solved = max_size(hist, positions, cand, acct, m, target=target, iterations=10)
    out: dict[str, Any] = {
        "market_id": order["market_id"],
        "feed": coin,
        "side": order.get("side"),
        "price": price,
        "stop": cand.stop,
        "take": cand.take,
        "target": target,
        "p_without": solved["p_without"],
        "max_size": solved["size"],
        "max_notional": None if solved["size"] is None else round(float(solved["size"]) * price, 2),
        "p_at_max_size": solved["p_breach"],
        "note": solved["reason"],
    }
    if order.get("size"):
        out["size"] = float(order["size"])
        out["p_with_order"] = p_with
        out["loss_at_stop"] = (
            None if cand.stop is None else round(loss_at_stop(cand, m.stop_slippage_bps / 1e4, m.commission_rate), 2)
        )
    return out


def _empty_history() -> History:
    return History(markets=[], z=np.zeros((0, 0)), s2_next=np.zeros(0), corr=np.zeros((0, 0)), lam=0.99, minutes=0)
