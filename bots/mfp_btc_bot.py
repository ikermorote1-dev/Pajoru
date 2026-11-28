#!/usr/bin/env python3
"""BTC bot for a MyFundedPerps account with a hard daily-loss reserve.

Risk guard (the point of this bot):
  daily limit L      = daily_loss_pct x starting_balance            (from the account API)
  reserve            = RESERVE_FRAC x L  (default 40 %: never spent)
  budget             = daily_loss_room - reserve                     (daily_loss_room = equity - daily floor)
  * a trade opens only if its worst-case loss (stop distance + round-trip fees + stop slippage buffer)
    fits in the budget AND leaves the static-drawdown room above the reserve;
  * every entry carries a server-side stop loss and take profit;
  * if equity ever comes within SAFETY of the reserve while a position is open, the bot closes all
    positions, cancels all orders and stops trading until the next reset (midnight New York).

Signal (no proven edge; it is a mechanical test strategy): EMA(20)/EMA(50) crossover on closed
15-minute BTC candles from the Hyperliquid public API; stop = 1.5 x ATR(14), target = 2 x stop.

Standard library only. Key: env MFP_API_KEY (fp_test_... for the sandbox). Default host: sandbox.
Usage:  python3 mfp_btc_bot.py [--live-host] [--dry-run] [--test-order]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

SANDBOX = "https://sandbox.myfundedperpetuals.com"
LIVE = "https://developers.myfundedperpetuals.com"
MARKET = "binance|BTCUSDT"
RESERVE_FRAC = float(os.environ.get("MFP_RESERVE_FRAC", "0.40"))  # share of the daily limit never spent
SAFETY_FRAC = 0.03  # extra cushion (of L) above the reserve for the emergency exit
RISK_PCT = float(os.environ.get("MFP_RISK_PCT", "0.25"))  # % of starting balance risked per trade (cap)
LEVERAGE = float(os.environ.get("MFP_LEVERAGE", "5"))
SLIP_BUFFER_BPS = 10.0  # assumed extra slippage when the stop fills
POLL_S = 15
NY = ZoneInfo("America/New_York")


def log(event: str, **kw: object) -> None:
    rec = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "event": event, **kw}
    line = json.dumps(rec, default=str)
    print(line, flush=True)
    with open(os.environ.get("MFP_LOG", "mfp_btc_bot.log.jsonl"), "a") as f:
        f.write(line + "\n")


class Api:
    def __init__(self, base: str) -> None:
        self.base = base
        self.key = os.environ.get("MFP_API_KEY", "")
        if not self.key:
            sys.exit("set MFP_API_KEY (an fp_test_ key for the sandbox)")

    def call(self, method: str, path: str, body: dict | None = None, *, idem: bool = False) -> dict:
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if idem:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path} -> {e.code} {e.read()[:400]!r}") from None


def candles() -> list[dict]:
    start = int((time.time() - 3 * 86400) * 1000)
    body = json.dumps({"type": "candleSnapshot", "req": {"coin": "BTC", "interval": "15m", "startTime": start}}).encode()
    req = urllib.request.Request("https://api.hyperliquid.xyz/info", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        rows = json.loads(r.read())
    now_ms = time.time() * 1000
    return [c for c in rows if c["T"] < now_ms]  # closed candles only


def ema(values: list[float], n: int) -> list[float]:
    k, out = 2 / (n + 1), []
    for v in values:
        out.append(v if not out else out[-1] + k * (v - out[-1]))
    return out


def signal(cs: list[dict]) -> tuple[int, float, float]:
    """(+1 long / -1 short / 0 none, last close, ATR14) — a fresh crossover on the last closed candle."""
    close = [float(c["c"]) for c in cs]
    high, low = [float(c["h"]) for c in cs], [float(c["l"]) for c in cs]
    if len(close) < 60:
        return 0, close[-1] if close else math.nan, math.nan
    fast, slow = ema(close, 20), ema(close, 50)
    tr = [max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1])) for i in range(1, len(close))]
    atr = sum(tr[-14:]) / 14
    now, prev = fast[-1] - slow[-1], fast[-2] - slow[-2]
    side = 1 if now > 0 >= prev else -1 if now < 0 <= prev else 0
    return side, close[-1], atr


class Bot:
    def __init__(self, api: Api, dry_run: bool) -> None:
        self.api, self.dry = api, dry_run
        accts = [a for a in api.call("GET", "/v1/accounts")["data"] if a["status"] == "active"]
        if not accts:
            sys.exit("no active account for this key")
        self.acct = accts[0]["id"]
        self.halted_day: str | None = None
        self.last_signal_candle: int | None = None
        self.errors = 0
        log("start", account=accts[0]["account_number"], host=api.base, dry_run=dry_run, reserve_frac=RESERVE_FRAC)

    def snapshot(self) -> tuple[dict, float, float]:
        a = self.api.call("GET", f"/v1/accounts/{self.acct}")["data"]
        risk = a["risk"]
        limit = risk["requirements"]["daily_loss_pct"] / 100 * a["starting_balance"]
        return risk, limit, RESERVE_FRAC * limit

    def positions(self) -> list[dict]:
        return self.api.call("GET", f"/v1/positions?account_id={self.acct}")["data"]

    def flatten(self, why: str) -> None:
        log("emergency_flatten", reason=why)
        if self.dry:
            return
        self.api.call("POST", f"/v1/accounts/{self.acct}/cancel-all-orders", {}, idem=True)
        self.api.call("POST", f"/v1/accounts/{self.acct}/close-all-positions", {}, idem=True)

    def step(self) -> None:
        day = datetime.now(NY).date().isoformat()
        risk, limit, reserve = self.snapshot()
        if not risk["marks_complete"] or risk["equity"] is None:
            return
        room = risk["daily_loss_room"]
        open_pos = self.positions()
        # 1) guard: never let the daily room fall to the reserve
        if open_pos and room <= reserve + SAFETY_FRAC * limit:
            self.flatten(f"daily_loss_room {room:.2f} near reserve {reserve:.2f}")
            self.halted_day = day
            return
        if self.halted_day == day:
            return
        if self.halted_day and self.halted_day != day:
            log("new_day_resume", day=day, room=room)
            self.halted_day = None
        if open_pos or self.errors >= 5:
            return
        # 2) signal on the last closed candle, once per candle
        cs = candles()
        side, last, atr = signal(cs)
        if not cs or cs[-1]["t"] == self.last_signal_candle:
            return
        self.last_signal_candle = cs[-1]["t"]
        if side == 0 or not math.isfinite(atr) or atr <= 0:
            return
        # 3) size from the budget, never from hope
        budget = room - reserve - SAFETY_FRAC * limit
        dd_budget = risk["max_drawdown_room"] - reserve
        q = self.api.call("GET", f"/v1/markets/{MARKET.replace('|', '%7C')}/quote?side={'buy' if side > 0 else 'sell'}&size=0.01")["data"]
        px = q["ask"] if side > 0 else q["bid"]
        stop_dist = 1.5 * atr
        per_unit_loss = stop_dist + px * (2 * q["fee_bps"] + SLIP_BUFFER_BPS) / 1e4
        risk_usd = min(RISK_PCT / 100 * (risk["equity"] + 0), budget, dd_budget)
        size = math.floor(risk_usd / per_unit_loss / 0.001) * 0.001
        worst = size * per_unit_loss
        if size < 0.001 or size * px < 10 or worst > budget or worst > dd_budget:
            log("skip", side=side, budget=round(budget, 2), worst=round(worst, 2), size=size)
            return
        stop = px - side * stop_dist
        target = px + side * 2 * stop_dist
        order = {
            "account_id": self.acct, "market_id": MARKET, "side": "buy" if side > 0 else "sell", "size": round(size, 3),
            "leverage": LEVERAGE, "margin_mode": "cross", "type": "market", "expected_price": px,
            "slippage_tolerance_bps": 20, "stop_loss_price": round(stop, 1), "take_profit_price": round(target, 1),
            "client_order_id": f"btcbot-{uuid.uuid4().hex[:16]}",
        }
        log("entry", side=order["side"], size=order["size"], price=px, stop=order["stop_loss_price"],
            target=order["take_profit_price"], worst_case_loss=round(worst, 2), room=round(room, 2), reserve=round(reserve, 2))
        if not self.dry:
            res = self.api.call("POST", "/v1/orders", order, idem=True)
            log("order_result", result=res.get("data", res))

    def run(self) -> None:
        while True:
            try:
                self.step()
                self.errors = 0
            except Exception as exc:  # keep guarding; stop opening after repeated failures
                self.errors += 1
                log("error", count=self.errors, error=str(exc)[:500])
            time.sleep(POLL_S)


def close_position(api: Api, p: dict) -> dict:
    """Reduce-only market close of the whole position (the API requires the observed price)."""
    side = "sell" if p["side"] == "long" else "buy"
    q = api.call("GET", f"/v1/markets/{p['market_id'].replace('|', '%7C')}/quote?side={side}&size={p['size']}")["data"]
    body = {"expected_price": q["mid"], "slippage_tolerance_bps": 50}
    return api.call("POST", f"/v1/positions/{p['id']}/close", body, idem=True).get("data", {})


def test_order(api: Api) -> None:
    """Smallest possible protected trade, then close it: proves the connection end to end."""
    bot = Bot(api, dry_run=False)
    risk, limit, reserve = bot.snapshot()
    q = api.call("GET", f"/v1/markets/{MARKET.replace('|', '%7C')}/quote?side=buy&size=0.001")["data"]
    px = q["ask"]
    order = {"account_id": bot.acct, "market_id": MARKET, "side": "buy", "size": 0.001, "leverage": 1,
             "margin_mode": "cross", "type": "market", "expected_price": px, "slippage_tolerance_bps": 20,
             "stop_loss_price": round(px * 0.99, 1), "client_order_id": f"btcbot-test-{uuid.uuid4().hex[:12]}"}
    log("test_entry", price=px, room=risk["daily_loss_room"], limit=limit, reserve=reserve)
    log("test_order_result", result=api.call("POST", "/v1/orders", order, idem=True).get("data"))
    time.sleep(3)
    pos = bot.positions()
    log("test_positions", positions=pos)
    for p in pos:
        log("test_close", result=close_position(api, p))
    time.sleep(2)
    log("test_after", risk=bot.snapshot()[0])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-host", action="store_true", help="use the live API host (fp_live_ key)")
    ap.add_argument("--dry-run", action="store_true", help="log decisions, place nothing")
    ap.add_argument("--test-order", action="store_true", help="place and close one 0.001 BTC protected order")
    a = ap.parse_args()
    api = Api(LIVE if a.live_host else SANDBOX)
    if a.test_order:
        test_order(api)
    else:
        Bot(api, a.dry_run).run()
