#!/usr/bin/env python3
"""Multi-market bot for a MyFundedPerps account with a hard daily-loss reserve.

Risk guard (the point of this bot), applied to the whole portfolio:
  daily limit L      = daily_loss_pct x starting_balance               (from the account API)
  reserve            = RESERVE_FRAC x L  (default 40 %: never spent)
  budget             = daily_loss_room - reserve - safety              (daily_loss_room = equity - daily floor)
  * a new trade opens only if the worst-case loss of ALL open positions plus the new one (stop distance,
    round-trip fees, a stop-slippage buffer) fits in the budget, and leaves the static-drawdown room above
    the reserve;
  * every entry carries a server-side stop loss and take profit;
  * if equity comes within the safety margin of the reserve while positions are open, the bot cancels all
    orders, closes all positions and stops opening until the next reset (midnight New York).

Markets: every tradable MyFundedPerps market whose prices can be followed on the Hyperliquid public API
(crypto, US stocks, indices, metals, energy, some FX). Each mapping is checked at start-up: the Hyperliquid
price must be within 3 % of the MyFundedPerps quote, otherwise the market is skipped.

Signal (no proven edge; a mechanical test strategy): EMA(20)/EMA(50) crossover on closed 15-minute
candles; stop = 1.5 x ATR(14), target = 2 x stop.

Standard library only. Key: env MFP_API_KEY (fp_test_... for the sandbox). Default host: sandbox.
Usage:  python3 mfp_bot.py [--live-host] [--dry-run] [--until-closed-trades N [--deadline-hours H]]

--until-closed-trades N: stop opening once closed + open trades on the account reach N, exit when N trades
are closed (positions keep their server-side stop and target). After --deadline-hours, any position the
bot opened is closed at market and the bot exits.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SANDBOX = "https://sandbox.myfundedperpetuals.com"
LIVE = "https://developers.myfundedperpetuals.com"
HL = "https://api.hyperliquid.xyz/info"
RESERVE_FRAC = float(os.environ.get("MFP_RESERVE_FRAC", "0.40"))  # share of the daily limit never spent
SAFETY_FRAC = 0.03  # extra cushion (share of L) above the reserve
RISK_PCT = float(os.environ.get("MFP_RISK_PCT", "0.25"))  # % of equity risked per trade (cap)
MAX_POSITIONS = int(os.environ.get("MFP_MAX_POSITIONS", "8"))
LEVERAGE_CAP = float(os.environ.get("MFP_LEVERAGE", "5"))
SLIP_BUFFER_BPS = 10.0  # assumed extra slippage when a stop fills
POLL_S = 20
CANDLE_MS = 15 * 60_000
NY = ZoneInfo("America/New_York")
STATE = Path(os.environ.get("MFP_STATE", "mfp_bot_state.json"))
# MyFundedPerps symbol -> Hyperliquid name where they differ (validated by price at start-up)
ALIASES = {
    "XAU": "xyz:GOLD",
    "XAG": "xyz:SILVER",
    "XPT": "xyz:PLATINUM",
    "XPD": "xyz:PALLADIUM",
    "SAMSUNG": "xyz:SMSN",
    "SKHYNIX": "xyz:SKHY",
}


def log(event: str, **kw: object) -> None:
    rec = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "event": event, **kw}
    line = json.dumps(rec, default=str)
    print(line, flush=True)
    with open(os.environ.get("MFP_LOG", "mfp_bot.log.jsonl"), "a") as f:
        f.write(line + "\n")


def http_raw(
    url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None
) -> tuple[int, object, dict[str, str]]:
    """One HTTPS request: (status, parsed JSON body, headers). HTTP errors are returned, not raised."""
    data = json.dumps(body).encode() if body is not None else None
    h = {"Accept": "application/json", **({"Content-Type": "application/json"} if data else {}), **(headers or {})}
    if not url.startswith("https://"):
        raise ValueError(f"refusing a non-HTTPS URL: {url[:40]}")
    req = urllib.request.Request(url, data=data, headers=h, method=method)  # noqa: S310 (HTTPS checked above)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (HTTPS checked above)
            return r.status, json.loads(r.read() or b"{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed: object = json.loads(raw or b"{}")
        except ValueError:
            parsed = {"raw": raw[:300].decode(errors="replace")}
        return e.code, parsed, dict(e.headers)


def http_json(url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> object:
    status, out, _ = http_raw(url, method=method, body=body, headers=headers)
    if status >= 400:
        raise RuntimeError(f"{method} {url} -> {status} {str(out)[:300]}")
    return out


class ApiError(RuntimeError):
    def __init__(self, status: int, body: object, path: str) -> None:
        err = body.get("error", {}) if isinstance(body, dict) else {}
        self.status, self.code = status, err.get("code")
        self.request_id = err.get("request_id")
        self.details = err.get("details")
        message = err.get("message", str(body)[:200])
        super().__init__(f"{path} -> {status} {self.code}: {message} (request {self.request_id})")


class Api:
    """REST client following the developer guide (Errors and Rate Limits, Idempotency).

    * ``429``, ``500`` and ``503`` are retried with exponential backoff and jitter, never sooner than
      ``Retry-After``; a write is retried with the *same* ``Idempotency-Key`` so it cannot be placed twice.
    * ``X-RateLimit-Warning`` is logged (at most every 10 minutes).
    """

    RETRIES = 4

    def __init__(self, base: str) -> None:
        self.base = base
        self.key = os.environ.get("MFP_API_KEY", "")
        if not self.key:
            sys.exit("set MFP_API_KEY (an fp_test_ key for the sandbox)")
        self.warned_at = 0.0

    def request(
        self, method: str, path: str, body: dict | None = None, *, idem_key: str | None = None
    ) -> tuple[int, dict, dict[str, str]]:
        headers = {"Authorization": f"Bearer {self.key}"}
        if idem_key:
            headers["Idempotency-Key"] = idem_key
        delay = 1.0
        for attempt in range(self.RETRIES + 1):
            try:
                status, out, hdrs = http_raw(self.base + path, method=method, body=body, headers=headers)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:  # ambiguous: retry, same key
                if attempt == self.RETRIES:
                    raise RuntimeError(f"{method} {path}: network error {exc}") from None
                time.sleep(delay + random.uniform(0, delay))  # noqa: S311 - jitter
                delay *= 2
                continue
            warning = hdrs.get("X-RateLimit-Warning") or hdrs.get("x-ratelimit-warning")
            if warning and time.time() - self.warned_at > 600:
                self.warned_at = time.time()
                log("rate_limit_warning", warning=warning)
            if status in (429, 500, 503) and attempt < self.RETRIES:
                try:
                    after = float(hdrs.get("Retry-After") or hdrs.get("retry-after") or 0)
                except ValueError:
                    after = 0.0
                time.sleep(max(after, delay) + random.uniform(0, delay))  # noqa: S311 - jitter
                delay *= 2
                continue
            if status >= 400:
                raise ApiError(status, out, path)
            return status, out if isinstance(out, dict) else {"data": out}, hdrs
        raise RuntimeError(f"{method} {path}: retries exhausted")

    def call(self, method: str, path: str, body: dict | None = None, *, idem: bool = False) -> dict:
        return self.request(method, path, body, idem_key=str(uuid.uuid4()) if idem else None)[1]


class PajoruGate:
    """Asks a Pajoru server before every entry (POST /api/v1/risk/gate): GO, RESIZE or BLOCK.

    Fails closed: when the gate cannot answer, the bot does not place the order. The key goes to the Pajoru
    server once (POST /risk/mfp/connect), which holds it and answers with a token.
    """

    def __init__(self, base: str, key: str, breach_limit: float = 0.05) -> None:
        self.base = base.rstrip("/") + "/api/v1"
        local = self.base.startswith(("http://127.0.0.1", "http://localhost"))
        if not (self.base.startswith("https://") or local):
            raise ValueError("the gate URL must be HTTPS (or http://localhost for a local Pajoru)")
        self.key, self.limit = key, breach_limit
        self.token: str | None = None

    def _post(self, path: str, body: dict) -> tuple[int, dict]:
        req = urllib.request.Request(  # noqa: S310 (scheme checked in __init__)
            self.base + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 (scheme checked in __init__)
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    def check(self, account_id: str, market_id: str, side: str, size: float, stop: float) -> dict:
        for _ in range(2):
            if self.token is None:
                status, out = self._post("/risk/mfp/connect", {"api_key": self.key})
                if status >= 400:
                    raise RuntimeError(f"gate connect -> {status} {str(out)[:200]}")
                self.token = out["connection"]
            order = {"market_id": market_id, "side": side, "size": size, "stop": stop}
            body = {"api_key": self.token, "account_id": account_id, "order": order, "breach_limit": self.limit}
            status, out = self._post("/risk/gate", body)
            if status == 401:  # the token expired: connect again once
                self.token = None
                continue
            if status >= 400:
                raise RuntimeError(f"gate -> {status} {str(out)[:200]}")
            return dict(out["gate"])
        raise RuntimeError("gate: the connection was refused twice")


def q(market_id: str) -> str:
    return urllib.request.quote(market_id, safe="")


def round_to(x: float, step: float) -> float:
    decimals = max(0, -math.floor(math.log10(step))) if step < 1 else 0
    return round(round(x / step) * step, decimals)


def hl_candles(coin: str) -> list[dict]:
    start = int((time.time() - 1.5 * 86400) * 1000)  # 144 candles: enough for EMA(50), light on rate limits
    rows = http_json(
        HL, method="POST", body={"type": "candleSnapshot", "req": {"coin": coin, "interval": "15m", "startTime": start}}
    )
    now_ms = time.time() * 1000
    return [c for c in rows if c["T"] < now_ms] if isinstance(rows, list) else []  # closed candles only


def ema(values: list[float], n: int) -> list[float]:
    k, out = 2 / (n + 1), []
    for v in values:
        out.append(v if not out else out[-1] + k * (v - out[-1]))
    return out


def signal(cs: list[dict]) -> tuple[int, float, float]:
    """(+1 long / -1 short / 0 none, ATR14, |EMA gap|/ATR) — a fresh crossover on the last closed candle."""
    close = [float(c["c"]) for c in cs]
    if len(close) < 60:
        return 0, math.nan, 0.0
    high, low = [float(c["h"]) for c in cs], [float(c["l"]) for c in cs]
    fast, slow = ema(close, 20), ema(close, 50)
    tr = [max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1])) for i in range(1, len(close))]
    atr = sum(tr[-14:]) / 14
    now, prev = fast[-1] - slow[-1], fast[-2] - slow[-2]
    side = 1 if now > 0 >= prev else -1 if now < 0 <= prev else 0
    return side, atr, abs(now) / atr if atr > 0 else 0.0


class Bot:
    def __init__(
        self,
        api: Api,
        dry_run: bool,
        until_closed: int | None = None,
        deadline_hours: float = 12.0,
        gate: PajoruGate | None = None,
    ) -> None:
        self.api, self.dry, self.gate = api, dry_run, gate
        self.until_closed = until_closed
        self.deadline = time.time() + deadline_hours * 3600
        accts = [a for a in api.call("GET", "/v1/accounts")["data"] if a["status"] == "active"]
        if not accts:
            sys.exit("no active account for this key")
        self.acct = accts[0]["id"]
        self.halted_day: str | None = None
        self._policy: dict | None = None
        self._policy_at = 0.0
        self.last_margin = 0.0
        self.blocked: dict[str, str] = {}  # market_id -> NY day it was rejected
        self.last_scan_bucket = -1
        self.errors = 0
        self.errors_day: str | None = None
        self.state: dict[str, dict] = json.loads(STATE.read_text()) if STATE.exists() else {}
        self.universe = self.build_universe()
        self.universe_day = datetime.now(NY).date().isoformat()
        self.closed = self.closed_trades() if until_closed else 0
        log(
            "start",
            account=accts[0]["account_number"],
            host=api.base,
            dry_run=dry_run,
            markets=len(self.universe),
            reserve_frac=RESERVE_FRAC,
            risk_pct=RISK_PCT,
            max_positions=MAX_POSITIONS,
            until_closed_trades=until_closed,
            closed_trades=self.closed if until_closed else None,
        )

    # ---------------------------------------------------------------- universe
    def build_universe(self) -> dict[str, dict]:
        markets = self.api.call("GET", "/v1/markets")["data"]
        mids: dict[str, str] = {}
        for dex in ("", "xyz"):
            got = http_json(HL, method="POST", body={"type": "allMids", **({"dex": dex} if dex else {})})
            mids.update(got if isinstance(got, dict) else {})
        uni, skipped = {}, []
        for m in markets:
            s = m["symbol"]
            cands = (
                [m["coin"]]
                if m["provider"] == "hyperliquid"
                else [ALIASES.get(s), s, f"k{s[4:]}" if s.startswith("1000") else None, f"xyz:{s}"]
            )
            coin = next((c for c in cands if c and c in mids), None)
            if coin is None:
                skipped.append(s)
                continue
            quote = None
            for _attempt in range(2):  # transient errors happen; retry once
                try:
                    quote = self.api.call("GET", f"/v1/markets/{q(m['market_id'])}/quote")["data"]
                    break
                except Exception as exc:
                    err = str(exc)[-80:]
                    time.sleep(3)
            if quote is None:
                skipped.append(f"{s}(quote: {err})")
                continue
            try:
                ratio = float(mids[coin]) / float(quote["mid"])
            except (KeyError, TypeError, ValueError, ZeroDivisionError):  # one bad quote must not stop the build
                skipped.append(f"{s}(no usable quote mid)")
                continue
            if not 0.97 <= ratio <= 1.03:
                skipped.append(f"{s}(price mismatch {ratio:.3f})")
                continue
            uni[m["market_id"]] = {**m, "hl_coin": coin}
            time.sleep(2.1)  # stay under 30 GET/min per key in the sandbox
        log("universe", tradable=len(uni), skipped=skipped)
        return uni

    # ---------------------------------------------------------------- account
    def policy(self) -> dict:
        """Trading policy, read when the bot starts, every 10 minutes and after a rejection (Account trading
        policy: "do not poll this endpoint"; it uses the shared read budget)."""
        if self._policy is None or time.time() - self._policy_at > 600:
            self._policy = self.api.call("GET", f"/v1/accounts/{self.acct}/trading-policy")["data"]
            self._policy_at = time.time()
        return self._policy

    def snapshot(self) -> tuple[dict, float, float]:
        a = self.api.call("GET", f"/v1/accounts/{self.acct}")["data"]
        risk = a["risk"]
        req = risk["requirements"]
        limit = (req["daily_loss_pct"] or 0) / 100 * a["starting_balance"]
        if not limit:  # no daily limit: keep the reserve on the drawdown allowance instead (as in Bot Lab)
            return risk, limit, RESERVE_FRAC * (req.get("max_drawdown_pct") or 0) / 100 * a["starting_balance"]
        return risk, limit, RESERVE_FRAC * limit

    def positions(self) -> list[dict]:
        return self.api.call("GET", f"/v1/positions?account_id={self.acct}")["data"]

    def closed_trades(self) -> int:
        """Trades closed on the account so far: filled orders that left the position flat."""
        n, cursor = 0, None
        while True:
            page = self.api.call(
                "GET", f"/v1/fills?account_id={q(self.acct)}&limit=100" + (f"&cursor={q(cursor)}" if cursor else "")
            )
            n += sum(
                1
                for f in page.get("data") or []
                if f.get("status") == "filled" and float(f.get("position_size_after") or 0) == 0
            )
            cursor = page.get("next_cursor")
            if not page.get("has_more") or not cursor:
                return n

    def finish(self, open_pos: list[dict]) -> bool:
        """With --until-closed-trades: exit when done; close the bot's positions after the deadline."""
        if not self.until_closed:
            return False
        mine = [p for p in open_pos if p["market_id"] in self.state]
        if self.closed >= self.until_closed and not mine:
            log("finished", closed_trades=self.closed)
            sys.exit(0)
        if time.time() >= self.deadline:
            for p in mine:
                if not self.dry:
                    res = close_position(self.api, p)
                    log("deadline_close", market=p["market_id"], status=res.get("status"))
            log("finished", closed_trades=self.closed_trades(), reason="deadline")
            sys.exit(0)
        return self.closed + len(open_pos) >= self.until_closed  # enough trades: stop opening

    def committed_risk(self, open_pos: list[dict], equity: float) -> float:
        """Worst-case remaining loss of open positions: to their stop (from our records) or a full trade's risk."""
        total = 0.0
        for p in open_pos:
            rec = self.state.get(p["market_id"])
            total += rec["worst"] if rec else RISK_PCT / 100 * equity
        return total

    def flatten(self, why: str) -> None:
        log("emergency_flatten", reason=why)
        if self.dry:
            return
        bulk(self.api, f"/v1/accounts/{self.acct}/cancel-all-orders")
        bulk(self.api, f"/v1/accounts/{self.acct}/close-all-positions")

    # ---------------------------------------------------------------- loop
    def step(self) -> None:
        day = datetime.now(NY).date().isoformat()
        risk, limit, reserve = self.snapshot()
        if not risk["marks_complete"] or risk["equity"] is None:
            return
        room = risk["daily_loss_room"]
        open_pos = self.positions()
        held = {p["market_id"] for p in open_pos}
        gone = [m for m in self.state if m not in held]
        for mid in gone:
            log("position_closed", market=mid)
            self.state.pop(mid)
            self.save()
        if gone and self.until_closed:
            self.closed = self.closed_trades()
            log("progress", closed_trades=self.closed, target=self.until_closed, open=len(open_pos))
        if limit and open_pos and room <= reserve + SAFETY_FRAC * limit:
            self.flatten(f"daily_loss_room {room:.2f} near reserve {reserve:.2f}")
            self.halted_day = day
            return
        dd_room = risk.get("max_drawdown_room")
        if not limit and open_pos and reserve and dd_room is not None and dd_room <= reserve * (1 + SAFETY_FRAC):
            self.flatten(f"max_drawdown_room {dd_room:.2f} near reserve {reserve:.2f}")
            self.halted_day = day
            return
        if self.finish(open_pos):  # before the halt check: the deadline also holds on a halted day
            return
        if self.halted_day == day:
            return
        if self.universe_day != day:  # refresh markets (listings, transient failures) once per trading day
            self.universe, self.universe_day = self.build_universe(), day
        if self.halted_day and self.halted_day != day:
            log("new_day_resume", day=day, room=room)
            self.halted_day = None
        if self.errors >= 5 and self.errors_day != day:  # repeated failures pause opening until the next day
            log("errors_reset", day=day, count=self.errors)
            self.errors = 0
        bucket = int(time.time() * 1000 // CANDLE_MS)
        if bucket == self.last_scan_bucket or self.errors >= 5:
            return
        self.last_scan_bucket = bucket
        self.scan(day, risk, limit, reserve, open_pos, held)

    def scan(self, day: str, risk: dict, limit: float, reserve: float, open_pos: list[dict], held: set[str]) -> None:
        equity = risk["equity"]
        budget = (
            (risk["daily_loss_room"] - reserve - SAFETY_FRAC * limit) if limit else risk["max_drawdown_room"] - reserve
        )
        dd_budget = risk["max_drawdown_room"] - reserve
        free = min(budget, dd_budget) - self.committed_risk(open_pos, equity)
        slots = MAX_POSITIONS - len(open_pos)
        policy = self.policy()
        halt = policy.get("trading_halt") or {}
        if policy.get("manual_trading_blocked") or policy.get("opening_exposure_restricted") or halt.get("platform"):
            log("scan_skipped", reason="account or platform restricts opening")
            return
        signals = []
        for mid, m in self.universe.items():
            if mid in held or self.blocked.get(mid) == day:
                continue
            try:
                side, atr, strength = signal(hl_candles(m["hl_coin"]))
            except Exception as exc:
                log("candles_error", market=m["symbol"], error=str(exc)[:200])
                continue
            if side and math.isfinite(atr) and atr > 0:
                signals.append((strength, mid, side, atr))
            time.sleep(1.0)  # Hyperliquid public rate limit (weight per minute)
        signals.sort(reverse=True)
        log("scan", signals=len(signals), free_risk=round(free, 2), slots=slots, open=len(open_pos))
        available = float(risk["available_balance"])
        for _, mid, side, atr in signals:
            if slots <= 0 or free <= 0 or available <= 0:
                break
            spent = self.enter(day, mid, side, atr, equity, free, available)
            if spent:
                free -= spent
                slots -= 1
                available -= self.last_margin  # the next entry of this scan sees the margin already used

    def enter(self, day: str, mid: str, side: int, atr: float, equity: float, free: float, available: float) -> float:
        m = self.universe[mid]
        quote = self.api.call(
            "GET", f"/v1/markets/{q(mid)}/quote?side={'buy' if side > 0 else 'sell'}&size={m['min_size']}"
        )["data"]
        if not quote.get("fillable", True):
            log("skip", market=m["symbol"], reason="not fillable now")
            return 0.0
        px = float(quote.get("estimated_fill_price") or (quote["ask"] if side > 0 else quote["bid"]))
        stop_dist = 1.5 * atr
        per_unit = stop_dist + px * (2 * quote["fee_bps"] + SLIP_BUFFER_BPS) / 1e4
        lev = min(LEVERAGE_CAP, float(m["max_leverage"]))
        risk_usd = min(RISK_PCT / 100 * equity, free)
        size = math.floor(risk_usd / per_unit / m["size_step"]) * m["size_step"]
        size = min(size, math.floor(0.9 * available * lev / px / m["size_step"]) * m["size_step"])  # margin
        size = round(size, int(m["size_decimals"]))
        worst = size * per_unit
        if size < m["min_size"] or size * px < max(10.0, m["min_notional"]) or worst > free:
            log("skip", market=m["symbol"], reason="does not fit the risk budget", free=round(free, 2), size=size)
            return 0.0
        order = {
            "account_id": self.acct,
            "market_id": mid,
            "side": "buy" if side > 0 else "sell",
            "size": size,
            "leverage": lev,
            "margin_mode": "cross",
            "type": "market",
            "expected_price": quote["mid"],  # the quote's mid, as the quickstart asks; the server prices the fill
            "slippage_tolerance_bps": 30,
            "stop_loss_price": round_to(px - side * stop_dist, m["tick_size"]),
            "take_profit_price": round_to(px + side * 2 * stop_dist, m["tick_size"]),
            "client_order_id": f"mfpbot-{uuid.uuid4().hex[:16]}",
        }
        if self.gate is not None:
            try:
                g = self.gate.check(self.acct, mid, order["side"], size, order["stop_loss_price"])
            except Exception as exc:  # fail closed: no answer, no order
                log("gate_unavailable", market=m["symbol"], error=str(exc)[:200])
                return 0.0
            if g["decision"] == "BLOCK":
                log("gate_block", market=m["symbol"], size=size, reason=g["headline"])
                self.blocked[mid] = day
                return 0.0
            if g["decision"] == "RESIZE":
                steps = math.floor(float(g["suggested_size"]) / m["size_step"])
                new = round(steps * m["size_step"], int(m["size_decimals"]))
                if new < m["min_size"] or new * px < max(10.0, m["min_notional"]):
                    why = f"resized below the market minimum: {g['headline']}"
                    log("gate_block", market=m["symbol"], size=size, reason=why)
                    return 0.0
                log("gate_resize", market=m["symbol"], size=size, to=new, reason=g["headline"])
                size, order["size"], worst = new, new, new * per_unit
            else:
                log("gate_go", market=m["symbol"], size=size)
        log(
            "entry",
            market=m["symbol"],
            side=order["side"],
            size=size,
            price=px,
            stop=order["stop_loss_price"],
            target=order["take_profit_price"],
            worst_case_loss=round(worst, 2),
            free_before=round(free, 2),
        )
        self.last_margin = size * px / lev  # set before the dry-run return, so both paths account for it
        if self.dry:
            return worst
        try:
            res = place_order(self.api, order)
        except ApiError as exc:
            log("order_rejected", market=m["symbol"], status=exc.status, code=exc.code, request_id=exc.request_id)
            self.blocked[mid] = day
            self._policy = None  # refresh the trading policy after a rejection
            return 0.0
        res = await_order(self.api, res)
        log("order_result", market=m["symbol"], status=res.get("status"), fill_price=res.get("fill_price"))
        if res.get("status") != "filled":
            self.blocked[mid] = day
            self._policy = None
            return 0.0
        self.state[mid] = {"side": side, "size": size, "entry": px, "stop": order["stop_loss_price"], "worst": worst}
        self.save()
        return worst

    def save(self) -> None:
        STATE.write_text(json.dumps(self.state))

    def run(self) -> None:
        while True:
            try:
                self.step()
                if self.errors < 5:  # a run of 5 consecutive failures stops opening for the rest of the day
                    self.errors = 0
            except Exception as exc:  # keep guarding; stop opening after repeated failures
                self.errors += 1
                self.errors_day = datetime.now(NY).date().isoformat()
                log("error", count=self.errors, error=str(exc)[:500])
            time.sleep(POLL_S)


def place_order(api: Api, order: dict) -> dict:
    """POST /v1/orders with one Idempotency-Key for every retry; if the outcome stays unknown, find the order by
    its client_order_id (Idempotency: "if a response is lost, retrieve the order directly")."""
    key = str(uuid.uuid4())
    try:
        return api.request("POST", "/v1/orders", order, idem_key=key)[1].get("data", {})
    except ApiError:
        raise
    except RuntimeError:
        found = api.call("GET", f"/v1/orders?client_order_id={q(order['client_order_id'])}").get("data") or []
        if found:
            return found[0]
        raise


def await_order(api: Api, order: dict, timeout_s: float = 15.0) -> dict:
    """Read a pending order until it is filled or rejected, with backoff (Quickstart, step 4)."""
    delay, deadline = 0.5, time.time() + timeout_s
    while order.get("status") in ("pending", "executing", None) and order.get("id") and time.time() < deadline:
        time.sleep(delay)
        delay = min(4.0, delay * 2)
        order = api.call("GET", f"/v1/orders/{q(order['id'])}").get("data", order)
    return order


def bulk(api: Api, path: str, max_rounds: int = 60) -> dict:
    """Account-wide cancel or close: repeat the same request (same Idempotency-Key) until it completes."""
    key = str(uuid.uuid4())
    out: dict = {}
    for _ in range(max_rounds):
        try:
            status, out, hdrs = api.request("POST", path, {}, idem_key=key)
        except ApiError as exc:
            if exc.status == 409 and exc.code == "operation_in_progress":
                time.sleep(2.0)
                continue
            raise
        data = out.get("data", out)
        if status != 202 and data.get("status", "completed") == "completed":
            break
        try:
            time.sleep(float(hdrs.get("Retry-After") or hdrs.get("retry-after") or 1.0))
        except ValueError:
            time.sleep(1.0)
    log("bulk_done", path=path.rsplit("/", 1)[-1], status=(out.get("data") or out).get("status"))
    return out


def close_position(api: Api, p: dict) -> dict:
    """Reduce-only market close of the whole position (the API requires the observed price)."""
    side = "sell" if p["side"] == "long" else "buy"
    quote = api.call("GET", f"/v1/markets/{q(p['market_id'])}/quote?side={side}&size={p['size']}")["data"]
    return api.call(
        "POST",
        f"/v1/positions/{p['id']}/close",
        {"expected_price": quote["mid"], "slippage_tolerance_bps": 50},
        idem=True,
    ).get("data", {})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-host", action="store_true", help="use the live API host (fp_live_ key)")
    ap.add_argument("--dry-run", action="store_true", help="log decisions, place nothing")
    ap.add_argument("--until-closed-trades", type=int, default=None, help="stop after this many closed trades")
    ap.add_argument(
        "--deadline-hours", type=float, default=12.0, help="with --until-closed-trades: close and exit after"
    )
    ap.add_argument(
        "--gate", default=None, help="Pajoru URL to check every entry first, e.g. https://pajoru.onrender.com"
    )
    ap.add_argument("--breach-limit", type=float, default=0.05, help="with --gate: largest breach chance accepted")
    a = ap.parse_args()
    if a.until_closed_trades is not None and a.until_closed_trades < 1:
        sys.exit("--until-closed-trades must be at least 1")
    api = Api(LIVE if a.live_host else SANDBOX)
    gate = PajoruGate(a.gate, api.key, a.breach_limit) if a.gate else None
    Bot(api, a.dry_run, a.until_closed_trades, a.deadline_hours, gate).run()
