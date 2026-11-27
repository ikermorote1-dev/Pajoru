"""Market DNA kernels against simulated processes with known parameters (acceptance C-1)."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

from nexus.core.bars import Bars
from nexus.core.errors import InsufficientData
from nexus.dna.anomalies import return_shocks, score_detections, variance_breaks, volume_spikes
from nexus.dna.correlation import (
    correlation_matrix,
    covariance_to_correlation,
    fisher_ci,
    lead_lag,
    ledoit_wolf,
    mantegna_distance,
    rolling_correlation,
)
from nexus.dna.fingerprint import find_analogs, fingerprint, hill_tail_index, hurst_aggregated
from nexus.dna.regimes import fit_gaussian_hmm, regime_segments
from nexus.dna.seasonality import seasonality, weekday
from nexus.dna.volatility import estimators, ewma_variance, fit_garch11, simulate_garch11

H = 3_600_000


def gbm_bars(n: int, sigma: float, substeps: int, seed: int = 0) -> Bars:
    """Bars from a driftless GBM sampled ``substeps`` times per bar."""
    rng = np.random.default_rng(seed)
    incr = rng.standard_normal((n, substeps)) * sigma / math.sqrt(substeps)
    path = np.cumsum(incr, axis=1)
    log_open = np.r_[0.0, np.cumsum(path[:, -1])[:-1]]
    o = np.exp(log_open)
    c = np.exp(log_open + path[:, -1])
    hi = np.exp(log_open + np.maximum(path.max(axis=1), 0))
    lo = np.exp(log_open + np.minimum(path.min(axis=1), 0))
    return Bars(ts=np.arange(n, dtype=np.int64) * H, open=o, high=hi, low=lo, close=c, volume=np.ones(n))


class TestVolatility:
    def test_estimators_recover_sigma(self) -> None:
        sigma = 0.01
        b = gbm_bars(5000, sigma, substeps=1000)
        est = estimators(b)
        for name, var in est.items():
            assert math.sqrt(var) == pytest.approx(sigma, rel=0.05), name

    def test_range_estimators_are_more_efficient(self) -> None:
        """Across repeated samples, Parkinson has lower dispersion than close-to-close."""
        c2c, park = [], []
        for seed in range(30):
            e = estimators(gbm_bars(300, 0.01, 200, seed))
            c2c.append(math.sqrt(e["close_to_close"]))
            park.append(math.sqrt(e["parkinson"]))
        assert np.std(park) < np.std(c2c)

    def test_ewma_matches_definition(self) -> None:
        r = np.array([0.01, -0.02, 0.03, 0.0])
        v = ewma_variance(r, 0.9)
        expected = [r[0] ** 2]
        for x in r[1:]:
            expected.append(0.9 * expected[-1] + 0.1 * x**2)
        assert np.allclose(v, expected)

    def test_garch_recovers_parameters(self) -> None:
        rng = np.random.default_rng(42)
        omega, alpha, beta = 2e-6, 0.08, 0.90
        r = simulate_garch11(20_000, omega, alpha, beta, rng)
        fit = fit_garch11(r)
        assert fit.converged
        assert fit.alpha == pytest.approx(alpha, abs=0.03)
        assert fit.beta == pytest.approx(beta, abs=0.03)
        assert fit.persistence == pytest.approx(alpha + beta, abs=0.02)
        assert fit.long_run_var == pytest.approx(omega / (1 - alpha - beta), rel=0.25)
        assert all(v is not None and v > 0 for v in fit.standard_errors.values())
        # standardised squared residuals should show no remaining ARCH effects
        assert fit.ljung_box_sq["p_value"] > 0.01

    def test_garch_requires_data(self) -> None:
        with pytest.raises(InsufficientData):
            fit_garch11(np.zeros(10))


def simulate_hmm(T: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    A = np.array([[0.99, 0.01], [0.02, 0.98]])
    sig = np.array([0.01, 0.03])
    s = np.zeros(T, dtype=int)
    for t in range(1, T):
        s[t] = rng.choice(2, p=A[s[t - 1]])
    return rng.standard_normal(T) * sig[s], s


class TestRegimes:
    def test_recovers_state_sequence(self) -> None:
        x, s = simulate_hmm(3000, 1)
        fit = fit_gaussian_hmm(x, 2, seed=3)
        accuracy = float((fit.viterbi == s).mean())
        assert accuracy >= 0.90
        assert math.sqrt(fit.variances[0]) == pytest.approx(0.01, rel=0.15)
        assert math.sqrt(fit.variances[1]) == pytest.approx(0.03, rel=0.15)
        assert fit.labels == ("calm", "turbulent")
        assert np.allclose(fit.filtered.sum(axis=1), 1) and np.allclose(fit.smoothed.sum(axis=1), 1)

    def test_filtered_probabilities_are_causal(self) -> None:
        """Truncation invariance: filtered probs up to t do not change when later data is removed."""
        x, _ = simulate_hmm(1200, 2)
        fit = fit_gaussian_hmm(x, 2, seed=1)
        from nexus.dna.regimes import _forward_backward, _log_emission

        logb = _log_emission(x[:700], fit.means[None, :], fit.variances[None, :])
        alpha, *_ = _forward_backward(logb, fit.transmat[None], fit.startprob[None])
        assert np.allclose(alpha[:, 0, :], fit.filtered[:700])

    def test_segments(self) -> None:
        seg = regime_segments(np.arange(6), np.array([0, 0, 1, 1, 1, 0]), ("calm", "turbulent"))
        assert [(d["start"], d["end"], d["label"]) for d in seg] == [
            (0, 1, "calm"),
            (2, 4, "turbulent"),
            (5, 5, "calm"),
        ]

    def test_bic_selects_regimes_only_when_present(self) -> None:
        def bic_one_state(x: np.ndarray) -> float:
            var = x.var()
            ll = float(np.sum(-0.5 * np.log(2 * np.pi * var) - 0.5 * (x - x.mean()) ** 2 / var))
            return 2 * math.log(len(x)) - 2 * ll

        regime_data, _ = simulate_hmm(3000, 5)
        assert fit_gaussian_hmm(regime_data, 2, seed=0).bic < bic_one_state(regime_data)
        iid = np.random.default_rng(0).standard_normal(3000) * 0.02
        assert fit_gaussian_hmm(iid, 2, seed=0).bic > bic_one_state(iid)


class TestAnomalies:
    def test_return_shock_precision_recall(self) -> None:
        rng = np.random.default_rng(7)
        n = 20_000
        r = rng.standard_normal(n) * 0.01
        truth = np.sort(rng.choice(np.arange(200, n), 25, replace=False))
        r[truth] += rng.choice([-1, 1], 25) * 0.10  # 10 sigma shocks
        ts = np.arange(n, dtype=np.int64) * H
        found, z = return_shocks(ts, r, threshold=5.0)
        score = score_detections(np.array([a.ts for a in found]), ts[truth], tolerance_ms=0)
        assert score.recall >= 0.9
        assert score.precision >= 0.8
        assert np.isnan(z[:50]).all()

    def test_return_shocks_are_causal(self) -> None:
        rng = np.random.default_rng(1)
        r = rng.standard_normal(600) * 0.01
        ts = np.arange(600, dtype=np.int64)
        _, z_full = return_shocks(ts, r)
        _, z_cut = return_shocks(ts[:400], r[:400])
        assert np.allclose(z_full[:400], z_cut, equal_nan=True)

    def test_volume_spikes(self) -> None:
        rng = np.random.default_rng(3)
        v = np.exp(rng.normal(10, 0.3, 3000))
        v[[1000, 2000]] *= 30
        found, _ = volume_spikes(np.arange(3000, dtype=np.int64), v, window=168, threshold=6)
        assert {a.ts for a in found} == {1000, 2000}

    def test_variance_break_location(self) -> None:
        rng = np.random.default_rng(4)
        r = np.r_[rng.standard_normal(1000) * 0.01, rng.standard_normal(1000) * 0.03]
        breaks = variance_breaks(np.arange(2000, dtype=np.int64), r)
        assert breaks and abs(breaks[0].ts - 1000) <= 20
        assert breaks[0].value > 2

    def test_no_breaks_in_homogeneous_noise(self) -> None:
        r = np.random.default_rng(5).standard_normal(3000) * 0.01
        assert variance_breaks(np.arange(3000, dtype=np.int64), r) == []


class TestCorrelation:
    def test_matrix_and_fisher_interval(self) -> None:
        rng = np.random.default_rng(0)
        f = rng.standard_normal(5000)
        R = np.column_stack([f + 0.5 * rng.standard_normal(5000), f + 0.5 * rng.standard_normal(5000)])
        C = correlation_matrix(R)
        assert C[0, 1] == pytest.approx(0.8, abs=0.02)
        lo, hi = fisher_ci(C[0, 1], 5000)
        assert lo < C[0, 1] < hi and hi - lo < 0.03
        assert correlation_matrix(R, "spearman")[0, 1] == pytest.approx(0.79, abs=0.03)

    def test_ledoit_wolf_is_positive_definite_when_p_exceeds_n(self) -> None:
        R = np.random.default_rng(1).standard_normal((20, 50))
        lw = ledoit_wolf(R)
        assert np.all(np.linalg.eigvalsh(lw.covariance) > 0)
        assert 0 < lw.shrinkage <= 1
        assert lw.condition_number_shrunk < lw.condition_number_sample

    def test_ledoit_wolf_shrinkage_vanishes_with_data(self) -> None:
        R = np.random.default_rng(2).multivariate_normal(
            [0, 0, 0], [[1, 0.5, 0.2], [0.5, 1, 0.3], [0.2, 0.3, 1]], size=50_000
        )
        lw = ledoit_wolf(R)
        assert lw.shrinkage < 0.01
        assert covariance_to_correlation(lw.covariance)[0, 1] == pytest.approx(0.5, abs=0.02)

    def test_rolling_correlation_matches_numpy(self) -> None:
        rng = np.random.default_rng(3)
        x, y = rng.standard_normal(300), rng.standard_normal(300)
        rc = rolling_correlation(x, y, 50)
        assert np.isnan(rc[:49]).all()
        assert rc[120] == pytest.approx(np.corrcoef(x[71:121], y[71:121])[0, 1])

    def test_lead_lag_detects_known_lead(self) -> None:
        rng = np.random.default_rng(4)
        x = rng.standard_normal(5000)
        y = np.r_[np.zeros(3), x[:-3]] * 0.6 + rng.standard_normal(5000) * 0.8
        ll = lead_lag(x, y, max_lag=6)
        assert ll.best_lag == 3 and ll.significant

    def test_mantegna_distance(self) -> None:
        D = mantegna_distance(np.array([[1.0, -1.0], [-1.0, 1.0]]))
        assert D[0, 0] == 0 and D[0, 1] == pytest.approx(2.0)


class TestSeasonality:
    def test_detects_intraday_pattern(self) -> None:
        rng = np.random.default_rng(0)
        n = 24 * 120
        ts = np.arange(n, dtype=np.int64) * H
        hours = (ts // H) % 24
        scale = np.where((hours >= 13) & (hours <= 16), 2.0, 1.0)
        res = seasonality(ts, rng.standard_normal(n) * 0.01 * scale, np.ones(n))
        assert res.peak_hour in (13, 14, 15, 16)
        assert res.kruskal_p < 1e-6
        assert res.peak_to_trough > 1.5

    def test_weekday_epoch(self) -> None:
        assert weekday(np.array([0], dtype=np.int64))[0] == 3  # 1970-01-01 was a Thursday


class TestFingerprint:
    def test_random_walk_features(self) -> None:
        b = gbm_bars(4000, 0.01, 4)
        f = fingerprint(b, 8760)
        assert f["hurst"] == pytest.approx(0.5, abs=0.06)
        assert abs(f["acf1"]) < 0.05
        assert f["ann_vol"] == pytest.approx(0.01 * math.sqrt(8760), rel=0.05)

    def test_hill_index_of_pareto(self) -> None:
        x = np.random.default_rng(0).pareto(3.0, 200_000) + 1
        assert hill_tail_index(x, 0.02) == pytest.approx(3.0, rel=0.1)

    def test_hurst_of_trending_aggregates(self) -> None:
        rng = np.random.default_rng(1)
        r = np.convolve(rng.standard_normal(5000), np.ones(20) / 20, mode="same")  # persistent
        assert hurst_aggregated(r) > 0.6

    def test_analogs_do_not_overlap_the_query(self) -> None:
        b = gbm_bars(3000, 0.01, 4)
        q, analogs, n_candidates = find_analogs(
            b, window=200, step=20, k=5, horizon=50, periods_per_year=8760
        )
        assert len(analogs) == 5 and n_candidates > 5
        q_start = int(b.ts[len(b) - 200])
        for a in analogs:
            assert a.end + 50 * H < q_start  # outcome window fully before the query
        starts = sorted(a.start for a in analogs)
        assert all(s2 - s1 >= 200 * H for s1, s2 in itertools.pairwise(starts))
        assert set(q) >= {"ann_vol", "hurst"}
