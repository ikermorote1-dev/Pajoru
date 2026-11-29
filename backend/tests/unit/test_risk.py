"""Acceptance C-2 (Risk Intelligence) and the Prop Challenge Simulator."""

from __future__ import annotations

import json

import httpx
import numpy as np
import pytest
from scipy import stats

from nexus.butterfly.prop_challenge import TradeModel, simulate_challenge, simulate_level
from nexus.core.errors import ProviderError, ValidationFailed
from nexus.core.timeutil import to_ms
from nexus.data.providers.base import HttpClient
from nexus.risk import metrics, mfp_api
from nexus.risk.accounts import (
    equity_from_fills,
    parse_clearinghouse,
    parse_fills,
    parse_portfolio,
    parse_statement_csv,
    validate_address,
)
from nexus.risk.profiles import BUILTIN_PROFILES, LEGACY_PROFILE_IDS
from nexus.risk.rules import RuleParams, evaluate, trading_day_index

from ..conftest import FIXTURES

H = 3_600_000


class TestDrawdowns:
    def test_hand_computed_fixture(self) -> None:
        eq = np.array([100, 110, 99, 105, 120, 90, 95, 130], dtype=float)
        ts = np.arange(len(eq), dtype=np.int64)
        rep = metrics.drawdowns(ts, eq)
        assert rep.max_drawdown == pytest.approx(0.25)  # 120 → 90
        worst = rep.episodes[0]
        assert (worst.peak_ts, worst.trough_ts, worst.recovery_ts) == (4, 5, 7)
        assert worst.depth_amount == pytest.approx(30)
        second = rep.episodes[1]
        assert second.depth == pytest.approx(0.1) and second.recovery_ts == 4
        assert rep.current_drawdown == 0.0
        assert rep.time_under_water == pytest.approx(4 / 8)

    def test_unrecovered_drawdown(self) -> None:
        rep = metrics.drawdowns(np.arange(4, dtype=np.int64), np.array([100.0, 120, 100, 110]))
        assert rep.episodes[0].recovery_ts is None and not rep.episodes[0].recovered
        assert rep.current_drawdown == pytest.approx(1 - 110 / 120)


class TestTailRisk:
    def test_historical_matches_numpy_definition(self) -> None:
        r = np.random.default_rng(0).standard_normal(10_000) * 0.01
        tr = metrics.tail_risk(r, 0.99, bootstrap=100)
        q = np.quantile(r, 0.01)
        assert tr.historical_var == pytest.approx(-q)
        assert tr.historical_es == pytest.approx(-r[r <= q].mean())
        assert tr.hist_var_ci[0] < tr.historical_var < tr.hist_var_ci[1]

    def test_cornish_fisher_reduces_to_gaussian(self) -> None:
        # symmetric sample with zero skew and zero excess kurtosis by construction
        z = stats.norm.ppf(np.linspace(0.0005, 0.9995, 4001)) * 0.02
        tr = metrics.tail_risk(z, 0.99, bootstrap=0)
        assert abs(tr.skew) < 1e-9
        assert tr.cornish_fisher_var == pytest.approx(tr.gaussian_var, rel=0.02)

    def test_fat_tails_raise_cornish_fisher_var(self) -> None:
        r = np.random.default_rng(1).standard_t(3, 20_000) * 0.01
        tr = metrics.tail_risk(r, 0.99, bootstrap=0)
        assert tr.cornish_fisher_var > tr.gaussian_var

    def test_kelly_and_sizing(self) -> None:
        r = np.random.default_rng(2).normal(0.001, 0.02, 5000)
        k = metrics.kelly(r, bootstrap=200)
        assert k["ci_low"] < k["kelly_fraction"] < k["ci_high"]
        sz = metrics.fixed_fractional_size(50_000, 0.01, 0.02, 100.0)
        assert sz["risk_amount"] == 500 and sz["notional"] == 25_000 and sz["quantity"] == 250

    def test_wilson(self) -> None:
        lo, hi = metrics.wilson_interval(50, 100)
        assert lo < 0.5 < hi and hi - lo < 0.2


class TestRules:
    P = RuleParams(account_size=100_000, profit_target_pct=0.10, max_drawdown_pct=0.05, daily_loss_pct=0.03)

    def _series(self, values: list[float], start: str = "2025-01-01T00:00:00Z", step: int = H) -> tuple:
        t0 = to_ms(start)
        return np.array([t0 + i * step for i in range(len(values))], dtype=np.int64), np.array(values, dtype=float)

    def test_static_drawdown_breach_time(self) -> None:
        ts, eq = self._series([100_000, 98_000, 97_000, 95_500, 95_000, 96_000])
        ev = evaluate(self.P, ts, eq)
        assert ev.status == "failed"
        assert ev.breaches[0].rule == "daily_loss"  # 3 % daily loss reached before the 5 % floor
        p = self.P.model_copy(update={"daily_loss_pct": None})
        ev2 = evaluate(p, ts, eq)
        assert ev2.breaches[0].rule == "max_drawdown" and ev2.breaches[0].ts == ts[4]

    def test_daily_loss_resets_by_timezone(self) -> None:
        # -2.5 % before and -2.5 % after 00:00 UTC: two different UTC days, no breach
        ts = np.array([to_ms("2025-01-01T20:00:00Z"), to_ms("2025-01-01T23:00:00Z"), to_ms("2025-01-02T01:00:00Z")])
        eq = np.array([100_000.0, 97_500.0, 95_100.0])
        p = self.P.model_copy(update={"max_drawdown_pct": 0.2})
        assert evaluate(p, ts, eq).status == "active"
        # with the day resetting at 17:00 New York (22:00 UTC in winter) all three points share one day
        p_ny = p.model_copy(update={"daily_reset_timezone": "America/New_York", "daily_reset_hour": 17})
        days = trading_day_index(ts, "America/New_York", 17)
        assert days[1] == days[2]
        ev = evaluate(p_ny, ts, eq)
        assert ev.status == "failed" and ev.breaches[0].rule == "daily_loss"

    def test_trailing_vs_static(self) -> None:
        ts, eq = self._series([100_000, 104_000, 100_500, 98_900], step=24 * H)
        static = evaluate(self.P.model_copy(update={"daily_loss_pct": None}), ts, eq)
        trailing = evaluate(
            self.P.model_copy(
                update={
                    "drawdown_type": "trailing_intraday",
                    "daily_loss_pct": None,
                    "trailing_locks_at_start": False,
                }
            ),
            ts,
            eq,
        )
        assert static.status == "active"  # static floor 95 000
        assert trailing.status == "failed" and trailing.breaches[0].ts == ts[3]
        assert trailing.breaches[0].limit == pytest.approx(99_000)  # 104 000 − 5 000

    def test_trailing_eod_uses_daily_closes(self) -> None:
        """Intraday spike to 106k closing the day at 101k: the EOD floor uses 101k, the intraday floor 106k."""
        ts = np.array(
            [
                to_ms("2025-01-01T10:00:00Z"),
                to_ms("2025-01-01T12:00:00Z"),
                to_ms("2025-01-01T23:00:00Z"),
                to_ms("2025-01-02T10:00:00Z"),
            ]
        )
        eq = np.array([100_000.0, 106_000.0, 101_000.0, 96_500.0])
        base = self.P.model_copy(update={"daily_loss_pct": None, "trailing_locks_at_start": False})
        eod = evaluate(base.model_copy(update={"drawdown_type": "trailing_eod"}), ts, eq)
        assert eod.floors["max_drawdown"][3] == pytest.approx(96_000)
        assert eod.status == "active"
        intraday = evaluate(base.model_copy(update={"drawdown_type": "trailing_intraday"}), ts, eq)
        assert intraday.status == "failed" and intraday.breaches[0].limit == pytest.approx(101_000)

    def test_pass_and_distance_to_breach(self) -> None:
        ts, eq = self._series([100_000, 103_000, 107_000, 110_500], step=24 * H)
        ev = evaluate(self.P, ts, eq)
        assert ev.status == "passed" and ev.passed_at == ts[3]
        ts2, eq2 = self._series([100_000, 101_000, 99_000])
        ev2 = evaluate(self.P, ts2, eq2)
        assert ev2.status == "active"
        assert ev2.distance["to_max_drawdown_floor"] == pytest.approx(99_000 - 95_000)
        assert ev2.distance["to_daily_loss_floor"] == pytest.approx(99_000 - 97_000)
        assert ev2.progress_to_target == pytest.approx(-0.1)

    def test_min_days_and_consistency(self) -> None:
        ts, eq = self._series([100_000, 111_000], step=24 * H)
        p = self.P.model_copy(update={"min_trading_days": 3})
        assert evaluate(p, ts, eq).status == "active"
        p2 = self.P.model_copy(update={"consistency_max_day_share": 0.5})
        assert evaluate(p2, ts, eq).status == "active"  # single day = 100 % of profit


class TestProfiles:
    def test_mfp_profiles_follow_the_official_rules(self) -> None:
        mfp = {p["id"]: p for p in BUILTIN_PROFILES if p["firm"] == "MyFundedPerps"}
        expected = {  # (target, static drawdown, daily loss) from the firm's official documentation
            "mfp-select": (0.09, 0.03, 0.03),
            "mfp-prime": (0.12, 0.05, 0.03),
            "mfp-signature": (0.10, 0.06, 0.03),
            "mfp-elite-3-dll": (0.10, 0.05, 0.03),
            "mfp-elite-no-dll": (0.10, 0.05, None),
        }
        assert set(mfp) == set(expected)
        for pid, (target, dd, daily) in expected.items():
            p = mfp[pid]["params"]
            assert (p["profit_target_pct"], p["max_drawdown_pct"], p["daily_loss_pct"]) == (target, dd, daily)
            assert p["drawdown_type"] == "static"
            assert p["daily_reset_timezone"] == "America/New_York" and p["daily_reset_hour"] == 0
            assert p["commission_rate_per_fill"] == pytest.approx(0.0003)  # crypto: 0.03 % per fill
            assert mfp[pid]["verified"] is True
            assert all("docs.myfundedperpetuals.com" in src for src in mfp[pid]["source"]["sources"])
            RuleParams(**p)

    def test_legacy_ids_point_to_official_profiles(self) -> None:
        ids = {p["id"] for p in BUILTIN_PROFILES}
        assert set(LEGACY_PROFILE_IDS.values()) <= ids
        assert not set(LEGACY_PROFILE_IDS) & ids


class TestMyFundedPerpsApi:
    FIX = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())

    def _client(self, seen: list[httpx.Request], status: int = 200) -> HttpClient:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if status != 200:
                return httpx.Response(status, json={"error": {"code": "unauthorized", "message": "bad key"}})
            path = request.url.path
            if path == "/v1/accounts":
                return httpx.Response(200, json={"data": [{k: self.FIX["account"][k] for k in ("id", "status")}]})
            if path.endswith("/trading-policy"):
                return httpx.Response(200, json={"data": self.FIX["policy"]})
            if path == "/v1/positions":
                return httpx.Response(200, json={"data": []})
            return httpx.Response(200, json={"data": self.FIX["account"]})

        return HttpClient(transport=httpx.MockTransport(handler), retries=0)

    def test_key_prefix_selects_the_environment(self) -> None:
        assert mfp_api.environment_for("fp_test_abc") == ("sandbox", mfp_api.SANDBOX_URL)
        assert mfp_api.environment_for(" fp_live_abc ") == ("live", mfp_api.LIVE_URL)
        with pytest.raises(ValidationFailed):
            mfp_api.environment_for("sk-something-else")

    def test_rules_come_from_the_account(self) -> None:
        p = mfp_api.rules_to_params(self.FIX["account"], self.FIX["policy"])
        assert (p.account_size, p.profit_target_pct, p.max_drawdown_pct, p.daily_loss_pct) == (
            100_000,
            0.08,
            0.06,
            0.04,
        )
        assert p.drawdown_type == "static" and p.daily_reset_timezone == "America/New_York"
        assert p.consistency_max_day_share is None and p.commission_rate_per_fill == pytest.approx(0.0003)

    def test_snapshot_is_get_only_and_never_returns_the_key(self) -> None:
        seen: list[httpx.Request] = []
        key = "fp_test_secret_value_123"
        out = mfp_api.snapshot(key, http=self._client(seen))
        assert {r.method for r in seen} == {"GET"}
        assert all(r.url.host == "sandbox.myfundedperpetuals.com" for r in seen)
        assert all(r.headers["authorization"] == f"Bearer {key}" for r in seen)
        assert key not in json.dumps(out)
        a = out["accounts"][0]
        assert out["environment"] == "sandbox" and a["daily_loss"]["limit"] == 4_000
        assert a["daily_loss"]["room"] == pytest.approx(a["equity"] - a["daily_loss"]["floor"])
        assert 0 <= a["daily_loss"]["used_share"] < 1 and a["max_drawdown"]["limit"] == 6_000

    def test_rejected_key_is_reported_without_the_key(self) -> None:
        key = "fp_live_wrong_key_456"
        with pytest.raises(ProviderError) as exc:
            mfp_api.snapshot(key, http=self._client([], status=401))
        assert "rejected the key (live host)" in str(exc.value) and key not in str(exc.value)
        assert exc.value.details["status"] == 401


class TestSimulator:
    def test_gamblers_ruin_closed_form(self) -> None:
        """Symmetric ±1R walk, target +10R, floor −5R, no daily limit: P(pass) = 5 / 15."""
        params = RuleParams(account_size=100_000, profit_target_pct=0.10, max_drawdown_pct=0.05)
        model = TradeModel(kind="parametric", win_rate=0.5, reward_risk=1.0, trades_per_day=5, poisson_trades=False)
        out = simulate_level(params, model, 0.01, n_paths=20_000, max_days=2000, seed=1)
        assert out.p_unresolved < 0.002
        assert out.p_pass == pytest.approx(1 / 3, abs=0.015)
        assert out.p_pass_ci[0] < 1 / 3 < out.p_pass_ci[1]
        assert out.p_fail_daily == 0.0

    def test_same_seed_same_result(self) -> None:
        params = RuleParams(
            account_size=50_000,
            profit_target_pct=0.1,
            max_drawdown_pct=0.06,
            daily_loss_pct=0.03,
            commission_rate_per_fill=0.00005,
        )
        model = TradeModel(kind="parametric", win_rate=0.45, reward_risk=1.8)
        a = simulate_challenge(params, model, [0.005, 0.01], n_paths=2000, max_days=60, seed=7)
        b = simulate_challenge(params, model, [0.005, 0.01], n_paths=2000, max_days=60, seed=7)
        assert [x.p_pass for x in a] == [x.p_pass for x in b]

    def test_daily_limit_binds_at_high_risk(self) -> None:
        params = RuleParams(account_size=50_000, profit_target_pct=0.1, max_drawdown_pct=0.06, daily_loss_pct=0.03)
        model = TradeModel(kind="parametric", win_rate=0.5, reward_risk=1.0, trades_per_day=6)
        low, high = simulate_challenge(params, model, [0.0025, 0.02], n_paths=3000, max_days=90, seed=3)
        assert high.p_fail_daily > low.p_fail_daily

    def test_commission_reduces_expectancy(self) -> None:
        base = RuleParams(account_size=50_000, profit_target_pct=0.1, max_drawdown_pct=0.06)
        fee = base.model_copy(update={"commission_rate_per_fill": 0.0005})
        model = TradeModel(kind="parametric", win_rate=0.5, reward_risk=1.0, stop_distance_pct=0.005)
        a = simulate_level(base, model, 0.01, n_paths=500, max_days=30, seed=0)
        b = simulate_level(fee, model, 0.01, n_paths=500, max_days=30, seed=0)
        assert b.expected_r_per_trade < a.expected_r_per_trade
        assert b.mean_fees > 0

    def test_empirical_model_validation(self) -> None:
        with pytest.raises(ValidationFailed):
            TradeModel(kind="empirical", r_multiples=(1.0, -1.0)).validate()


class TestAccounts:
    def test_hyperliquid_fixtures(self) -> None:
        state = parse_clearinghouse(json.loads((FIXTURES / "hyperliquid_clearinghouse_hlp.json").read_text()))
        assert state.account_value > 0 and isinstance(state.positions, list)
        ts, val = parse_portfolio(json.loads((FIXTURES / "hyperliquid_portfolio_hlp.json").read_text()), "day")
        assert len(ts) == len(val) > 0 and np.all(np.diff(ts) >= 0)
        fills = parse_fills(json.loads((FIXTURES / "hyperliquid_fills_sample.json").read_text()))
        assert len(fills) == 4 and fills[0].side in ("buy", "sell") and fills[0].fee >= 0

    def test_address_validation(self) -> None:
        assert validate_address("0x" + "ab" * 20) == "0x" + "ab" * 20
        for bad in ("0x123", "abc", "0x" + "zz" * 20):
            with pytest.raises(ValidationFailed):
                validate_address(bad)

    def test_statement_csv_and_equity(self) -> None:
        text = (
            "Time,Symbol,Side,Qty,Price,Fee,Realized PnL\n"
            "2025-01-01T10:00:00Z,BTC-PERP,Buy,0.1,60000,0.3,0\n"
            "2025-01-01T12:00:00Z,BTC-PERP,Sell,0.1,61000,0.3,100\n"
        )
        fills = parse_statement_csv(text)
        assert [f.side for f in fills] == ["buy", "sell"]
        _, eq = equity_from_fills(fills, 50_000)
        assert eq.tolist() == [50_000, 49_999.7, 50_099.4]
