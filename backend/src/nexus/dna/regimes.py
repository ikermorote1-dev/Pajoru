"""Gaussian hidden Markov model for market regimes (System 01).

Baum–Welch EM with scaled forward–backward recursions, several random restarts run
in parallel (vectorised), Viterbi decoding, and two kinds of state probabilities:

* **filtered** P(state_t | x_1..x_t) — causal given the parameters;
* **smoothed** P(state_t | x_1..x_T) — uses future observations (in-sample only).

States are ordered by variance (calm → turbulent) so labels are stable across fits.
Reference: Rabiner (1989) *A Tutorial on Hidden Markov Models*; Hamilton (1989).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from nexus.core.bars import FloatArray, IntArray
from nexus.core.errors import InsufficientData, ValidationFailed

LABELS = {
    2: ("calm", "turbulent"),
    3: ("calm", "normal", "turbulent"),
    4: ("calm", "normal", "elevated", "turbulent"),
}


@dataclass
class HMMFit:
    n_states: int
    labels: tuple[str, ...]
    means: FloatArray
    variances: FloatArray
    transmat: FloatArray
    startprob: FloatArray
    loglik: float
    aic: float
    bic: float
    n_iter: int
    converged: bool
    restarts: int
    filtered: FloatArray = field(repr=False)
    smoothed: FloatArray = field(repr=False)
    viterbi: IntArray = field(repr=False)

    @property
    def expected_durations(self) -> FloatArray:
        stay = np.clip(np.diag(self.transmat), 0, 1 - 1e-12)
        out: FloatArray = 1.0 / (1.0 - stay)
        return out


def _log_emission(x: FloatArray, means: FloatArray, variances: FloatArray) -> FloatArray:
    """log N(x_t; μ_rk, σ²_rk) with shape (T, R, K)."""
    d = x[:, None, None] - means[None, :, :]
    out: FloatArray = -0.5 * (np.log(2 * np.pi * variances)[None, :, :] + d * d / variances[None, :, :])
    return out


def _forward_backward(
    logB: FloatArray, A: FloatArray, pi: FloatArray
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]:
    """Scaled forward–backward for R restarts at once.

    Returns alpha_hat (T,R,K), beta_hat (T,R,K), scale c (T,R), emission B~ (T,R,K), loglik (R,).
    """
    T, R, K = logB.shape
    m = logB.max(axis=2)  # (T, R) row maxima to avoid underflow
    B = np.exp(logB - m[:, :, None])
    alpha = np.empty((T, R, K))
    c = np.empty((T, R))
    a = pi * B[0]
    c[0] = a.sum(axis=1)
    alpha[0] = a / c[0][:, None]
    for t in range(1, T):
        a = np.matmul(alpha[t - 1][:, None, :], A)[:, 0, :] * B[t]
        s = a.sum(axis=1)
        c[t] = s
        alpha[t] = a / s[:, None]
    beta = np.empty((T, R, K))
    beta[-1] = 1.0
    for t in range(T - 2, -1, -1):
        w = B[t + 1] * beta[t + 1]
        beta[t] = np.matmul(A, w[:, :, None])[:, :, 0] / c[t + 1][:, None]
    loglik = np.log(c).sum(axis=0) + m.sum(axis=0)
    return alpha, beta, c, B, loglik


def _viterbi(logB: FloatArray, logA: FloatArray, logpi: FloatArray) -> IntArray:
    T, K = logB.shape
    delta = logpi + logB[0]
    back = np.zeros((T, K), dtype=np.int64)
    for t in range(1, T):
        scores = delta[:, None] + logA
        back[t] = scores.argmax(axis=0)
        delta = scores.max(axis=0) + logB[t]
    path = np.empty(T, dtype=np.int64)
    path[-1] = int(delta.argmax())
    for t in range(T - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    return path


def fit_gaussian_hmm(
    x: FloatArray,
    n_states: int = 2,
    *,
    restarts: int = 4,
    max_iter: int = 150,
    tol: float = 1e-6,
    seed: int = 0,
) -> HMMFit:
    x = np.asarray(x, dtype=np.float64)
    x = x[np.isfinite(x)]
    T = len(x)
    if n_states not in LABELS:
        raise ValidationFailed("n_states must be 2, 3 or 4")
    if 50 * n_states > T:
        raise InsufficientData(f"HMM with {n_states} states needs at least {50 * n_states} observations")
    rng = np.random.Generator(np.random.PCG64(seed))
    K, R = n_states, restarts
    sd = float(x.std())
    if sd == 0:
        raise InsufficientData("observations have zero variance")
    var_floor = 1e-6 * sd * sd

    # initialisation: variance quantiles of |x| plus jitter per restart
    qs = np.quantile(np.abs(x - x.mean()), np.linspace(0.2, 0.9, K))
    means = np.tile(np.full(K, x.mean()), (R, 1)) + rng.normal(0, 0.05 * sd, (R, K))
    variances = np.tile(np.maximum((qs * 1.25) ** 2, var_floor), (R, 1)) * rng.uniform(0.7, 1.3, (R, K))
    A = np.full((R, K, K), 0.05 / max(K - 1, 1))
    for r in range(R):
        np.fill_diagonal(A[r], 0.95)
        A[r] = A[r] * rng.uniform(0.9, 1.1, (K, K))
        A[r] /= A[r].sum(axis=1, keepdims=True)
    pi = np.full((R, K), 1.0 / K)

    prev = np.full(R, -np.inf)
    n_iter = 0
    converged = np.zeros(R, dtype=bool)
    for n_iter in range(1, max_iter + 1):  # noqa: B007 - n_iter is reported
        logB = _log_emission(x, means, variances)
        alpha, beta, c, B, loglik = _forward_backward(logB, A, pi)
        gamma = alpha * beta
        gamma /= gamma.sum(axis=2, keepdims=True)
        w = B[1:] * beta[1:] / c[1:, :, None]  # (T-1, R, K)
        xi_sum = np.einsum("tri,trj->rij", alpha[:-1], w) * A
        # M-step
        pi = gamma[0] + 1e-12
        pi /= pi.sum(axis=1, keepdims=True)
        A = xi_sum + 1e-12
        A /= A.sum(axis=2, keepdims=True)
        g = gamma.sum(axis=0)  # (R, K)
        means = np.einsum("trk,t->rk", gamma, x) / g
        d = x[:, None, None] - means[None, :, :]
        variances = np.maximum(np.einsum("trk,trk->rk", gamma, d * d) / g, var_floor)
        converged = np.abs(loglik - prev) < tol * np.maximum(1.0, np.abs(loglik))
        prev = loglik
        if converged.all():
            break

    best = int(np.argmax(prev))
    order = np.argsort(variances[best])
    means_b = means[best][order]
    var_b = variances[best][order]
    A_b = A[best][np.ix_(order, order)]
    pi_b = pi[best][order]

    logB1 = _log_emission(x, means_b[None, :], var_b[None, :])
    alpha1, beta1, _, _, ll_final = _forward_backward(logB1, A_b[None], pi_b[None])
    filtered = alpha1[:, 0, :]
    smoothed = alpha1[:, 0, :] * beta1[:, 0, :]
    smoothed /= smoothed.sum(axis=1, keepdims=True)
    path = _viterbi(logB1[:, 0, :], np.log(A_b + 1e-300), np.log(pi_b + 1e-300))
    final_loglik = float(ll_final[0])
    n_params = (K - 1) + K * (K - 1) + 2 * K
    return HMMFit(
        n_states=K,
        labels=LABELS[K],
        means=means_b,
        variances=var_b,
        transmat=A_b,
        startprob=pi_b,
        loglik=final_loglik,
        aic=2 * n_params - 2 * final_loglik,
        bic=n_params * math.log(T) - 2 * final_loglik,
        n_iter=n_iter,
        converged=bool(converged[best]),
        restarts=R,
        filtered=filtered,
        smoothed=smoothed,
        viterbi=path,
    )


def regime_segments(ts: IntArray, states: IntArray, labels: tuple[str, ...]) -> list[dict[str, object]]:
    """Run-length encode a state path into labelled segments."""
    if len(states) == 0:
        return []
    change = np.flatnonzero(np.diff(states)) + 1
    starts = np.r_[0, change]
    ends = np.r_[change, len(states)] - 1
    return [
        {
            "start": int(ts[s]),
            "end": int(ts[e]),
            "state": int(states[s]),
            "label": labels[int(states[s])],
            "bars": int(e - s + 1),
        }
        for s, e in zip(starts, ends, strict=True)
    ]
