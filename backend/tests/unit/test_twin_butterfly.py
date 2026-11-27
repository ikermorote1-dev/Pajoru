"""Acceptance D-1 (Market Twin kernels) and D-3 (Butterfly models)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from nexus.butterfly.models import calibrate, path_statistics, simulate, stationary_bootstrap_matrix
from nexus.dna.correlation import mantegna_distance
from nexus.twin.network import (
    absorption_ratio,
    classical_mds,
    layout_3d,
    mean_displacement,
    procrustes_align,
    snapshot,
    timeline,
)


def _factor_returns(T: int, N: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    f = rng.standard_normal((T, 2))
    load = rng.uniform(0.2, 1.0, (N, 2))
    return f @ load.T * 0.01 + rng.standard_normal((T, N)) * 0.01


class TestTwin:
    def test_mst_is_spanning_tree(self) -> None:
        R = _factor_returns(2000, 12, 0)
        snap = snapshot([f"A{i}" for i in range(12)], R, 0, 1, ppy=8760)
        assert len(snap.mst_edges) == 11
        parent = list(range(12))

        def find(x: int) -> int:
            while parent[x] != x:
                x = parent[x]
            return x

        for i, j, _ in snap.mst_edges:
            parent[find(i)] = find(j)
        assert len({find(i) for i in range(12)}) == 1  # connected
        js = snap.to_json(0.5)
        assert sum(e["mst"] for e in js["edges"]) == 11
        assert 0 < js["stats"]["absorption_ratio"] <= 1

    def test_mds_recovers_euclidean_configuration(self) -> None:
        X = np.random.default_rng(1).standard_normal((20, 3))
        D = np.sqrt(((X[:, None] - X[None]) ** 2).sum(-1))
        _, stress = classical_mds(D, 3)
        assert stress < 1e-8

    def test_smacof_never_increases_stress_and_uncollapses_equicorrelated_groups(self) -> None:
        """Classical MDS projects a nearly equicorrelated group onto the top eigenvectors, where it collapses."""
        n = 8
        C = np.full((n, n), 0.75)
        C[7, :] = C[:, 7] = 0.3
        np.fill_diagonal(C, 1.0)
        D = mantegna_distance(C)
        np.fill_diagonal(D, 0.0)
        X0, s0 = classical_mds(D, 3)
        X, s = layout_3d(D)
        assert s < 0.5 * s0

        def closest_pair(Y: np.ndarray) -> float:
            d = np.sqrt(((Y[:7, None] - Y[None, :7]) ** 2).sum(-1))
            return float(d[np.triu_indices(7, 1)].min())

        assert closest_pair(X0) < 0.1 < 0.45 < closest_pair(X)  # target distance √0.5 ≈ 0.71
        rng = np.random.default_rng(5)
        for _ in range(5):
            Dn = mantegna_distance(np.corrcoef(rng.standard_normal((120, 12)).T))
            np.fill_diagonal(Dn, 0.0)
            assert layout_3d(Dn)[1] <= classical_mds(Dn, 3)[1] + 1e-12
        exact = rng.standard_normal((10, 3))
        De = np.sqrt(((exact[:, None] - exact[None]) ** 2).sum(-1))
        assert layout_3d(De)[1] < 1e-8

    def test_mds_stress_reflects_dimensionality(self) -> None:
        """Low-dimensional correlation structure embeds well in 3-D; noisy, high-dimensional structure does not.

        The stress value is reported with every snapshot so the UI can say how faithful the 3-D layout is.
        """
        rng = np.random.default_rng(2)
        f = rng.standard_normal((3000, 2))
        load = rng.uniform(0.2, 1.0, (15, 2))
        low_dim = f @ load.T * 0.01 + rng.standard_normal((3000, 15)) * 0.001
        labels = [f"A{i}" for i in range(15)]
        good = snapshot(labels, low_dim, 0, 1, ppy=8760)
        noisy = snapshot(labels, _factor_returns(3000, 15, 2), 0, 1, ppy=8760)
        assert good.stress < 0.2
        assert noisy.stress > good.stress

    def test_procrustes_reduces_frame_jumps(self) -> None:
        R = _factor_returns(4000, 10, 3)
        labels = [f"A{i}" for i in range(10)]
        ts = np.arange(4000, dtype=np.int64)
        aligned = timeline(labels, ts, R, window=800, step=200, ppy=8760)
        raw = [snapshot(labels, R[e - 800 : e], 0, 1, ppy=8760) for e in range(800, 4001, 200)]
        assert mean_displacement(aligned) < mean_displacement(raw)

    def test_procrustes_exact_rotation(self) -> None:
        X = np.random.default_rng(4).standard_normal((8, 3))
        theta = 0.7
        Rz = np.array([[math.cos(theta), -math.sin(theta), 0], [math.sin(theta), math.cos(theta), 0], [0, 0, 1]])
        assert np.allclose(procrustes_align(X, X @ Rz), X)

    def test_absorption_ratio_bounds(self) -> None:
        assert absorption_ratio(np.eye(10), 2) == pytest.approx(0.2)
        assert absorption_ratio(np.ones((10, 10)), 1) == pytest.approx(1.0)


class TestButterflyModels:
    def test_gbm_matches_analytical_moments(self) -> None:
        r = np.random.default_rng(0).normal(0.0002, 0.01, 5000)
        cal = calibrate("gbm", r)
        paths = simulate(cal, r, 20_000, 100, np.random.Generator(np.random.PCG64(1)))
        term = paths.sum(axis=1)
        assert term.mean() == pytest.approx(cal.mu * 100, abs=4 * cal.sigma * 10 / math.sqrt(20_000))
        assert term.std() == pytest.approx(cal.sigma * 10, rel=0.02)

    def test_same_seed_identical_paths(self) -> None:
        r = np.random.default_rng(1).standard_t(4, 3000) * 0.01
        for model in ("gbm", "bootstrap", "garch_fhs", "jump_diffusion"):
            cal = calibrate(model, r)
            a = simulate(cal, r, 200, 50, np.random.Generator(np.random.PCG64(9)))
            b = simulate(cal, r, 200, 50, np.random.Generator(np.random.PCG64(9)))
            assert np.array_equal(a, b), model

    def test_bootstrap_preserves_first_two_moments(self) -> None:
        r = np.random.default_rng(2).standard_t(5, 4000) * 0.01
        cal = calibrate("bootstrap", r)
        paths = simulate(cal, r, 500, 400, np.random.Generator(np.random.PCG64(3)))
        assert paths.mean() == pytest.approx(r.mean(), abs=2e-4)
        assert paths.std() == pytest.approx(r.std(), rel=0.03)

    def test_stationary_bootstrap_blocks(self) -> None:
        idx = stationary_bootstrap_matrix(1000, 50, 300, 20.0, np.random.Generator(np.random.PCG64(4)))
        consecutive = (np.diff(idx, axis=1) == 1) | (np.diff(idx, axis=1) == -999)
        assert consecutive.mean() == pytest.approx(1 - 1 / 20, abs=0.02)
        assert idx.min() >= 0 and idx.max() < 1000

    def test_vol_multiplier_scales_dispersion(self) -> None:
        r = np.random.default_rng(5).normal(0, 0.01, 3000)
        cal = calibrate("gbm", r)
        a = simulate(cal, r, 5000, 50, np.random.Generator(np.random.PCG64(1)), vol_multiplier=1.0)
        b = simulate(cal, r, 5000, 50, np.random.Generator(np.random.PCG64(1)), vol_multiplier=2.0)
        assert (b - cal.mu).std() == pytest.approx(2 * (a - cal.mu).std(), rel=1e-9)

    def test_garch_fhs_clusters_volatility(self) -> None:
        from nexus.dna.volatility import simulate_garch11

        r = simulate_garch11(6000, 2e-6, 0.1, 0.88, np.random.default_rng(6))
        cal = calibrate("garch_fhs", r)
        paths = simulate(cal, r, 300, 500, np.random.Generator(np.random.PCG64(7)))
        sq = paths**2
        lag1 = np.mean([np.corrcoef(p[:-1], p[1:])[0, 1] for p in sq])
        assert lag1 > 0.05  # squared returns autocorrelated: clustering survives simulation

    def test_path_statistics(self) -> None:
        paths = np.log(np.array([[1.1, 0.5, 2.0]]))  # +10 %, −50 %, ×2
        st = path_statistics(paths)
        assert st["terminal_return"][0] == pytest.approx(0.1)
        assert st["max_drawdown"][0] == pytest.approx(0.5)
