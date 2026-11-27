"""Market Twin network computation (System 02).

* Mantegna distance d = √(2(1−ρ)) and minimum spanning tree (Mantegna 1999).
* Average-linkage hierarchical clusters on the distance matrix.
* 3-D layout: classical multidimensional scaling as the starting point, refined by SMACOF stress
  majorisation (de Leeuw 1977), which minimises stress directly and never increases it. Nearly
  equicorrelated groups collapse towards the centre under classical MDS alone. Successive snapshots are
  aligned with orthogonal Procrustes so nodes do not jump between frames (rotation/reflection only).
* Absorption ratio (Kritzman et al. 2011): share of variance explained by the top
  eigenvectors — a systemic-coupling indicator.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.sparse.csgraph import minimum_spanning_tree
from scipy.spatial.distance import squareform

from nexus.core.bars import FloatArray, IntArray
from nexus.core.errors import InsufficientData
from nexus.dna.correlation import correlation_matrix, mantegna_distance


def kruskal_stress(X: FloatArray, D: FloatArray) -> float:
    """Kruskal stress-1 of a layout X against target distances D."""
    dx = np.sqrt(((X[:, None, :] - X[None, :, :]) ** 2).sum(-1))
    iu = np.triu_indices(len(D), 1)
    denom = float((D[iu] ** 2).sum())
    return float(np.sqrt(((dx[iu] - D[iu]) ** 2).sum() / denom)) if denom > 0 else 0.0


def smacof(D: FloatArray, X0: FloatArray, *, max_iter: int = 200, tol: float = 1e-4) -> tuple[FloatArray, float]:
    """Unweighted SMACOF (Guttman transform) from a starting layout; returns the layout and its stress-1.

    Each iteration minimises a majorising function of raw stress, so stress never increases; the centroid of
    the layout stays at the origin. Stops when stress improves by less than ``tol`` (relative).
    """
    n = len(D)
    iu = np.triu_indices(n, 1)
    denom = float((D[iu] ** 2).sum())
    if denom <= 0:
        return X0, 0.0
    X = X0 - X0.mean(axis=0)

    def dist(Y: FloatArray) -> FloatArray:
        out: FloatArray = np.sqrt(((Y[:, None, :] - Y[None, :, :]) ** 2).sum(-1))
        return out

    dx = dist(X)
    s_prev = float(np.sqrt(((dx[iu] - D[iu]) ** 2).sum() / denom))
    for _ in range(max_iter):
        B = -np.divide(D, dx, out=np.zeros_like(D), where=dx > 1e-12)
        np.fill_diagonal(B, 0.0)
        np.fill_diagonal(B, -B.sum(axis=1))
        X_new = B @ X / n
        dx_new = dist(X_new)
        s = float(np.sqrt(((dx_new[iu] - D[iu]) ** 2).sum() / denom))
        if s > s_prev:  # numerical guard; majorisation guarantees s <= s_prev in exact arithmetic
            break
        X, dx = X_new, dx_new
        if s_prev - s < tol * s_prev:
            s_prev = s
            break
        s_prev = s
    return X, s_prev


def layout_3d(D: FloatArray) -> tuple[FloatArray, float]:
    """Classical MDS start, SMACOF refinement; the result's stress is never above the classical solution's."""
    X0, s0 = classical_mds(D, 3)
    if s0 < 1e-9 or len(D) < 4:
        return X0, s0
    X, s = smacof(D, X0)
    return (X, s) if s <= s0 else (X0, s0)


def classical_mds(D: FloatArray, dims: int = 3) -> tuple[FloatArray, float]:
    """Coordinates whose Euclidean distances approximate D, plus Kruskal stress-1."""
    n = len(D)
    J = np.eye(n) - np.ones((n, n)) / n
    B = -0.5 * J @ (D**2) @ J
    vals, vecs = np.linalg.eigh(B)
    order = np.argsort(vals)[::-1][:dims]
    lam = np.clip(vals[order], 0, None)
    X = vecs[:, order] * np.sqrt(lam)
    if X.shape[1] < dims:
        X = np.pad(X, ((0, 0), (0, dims - X.shape[1])))
    return X, kruskal_stress(X, D)


def procrustes_align(reference: FloatArray, X: FloatArray) -> FloatArray:
    """Rotate/reflect X (after centring) to best match ``reference``; translation follows the reference centroid."""
    rc = reference.mean(axis=0)
    xc = X.mean(axis=0)
    A, Bm = reference - rc, X - xc
    U, _, Vt = np.linalg.svd(Bm.T @ A)
    R = U @ Vt
    out: FloatArray = Bm @ R + rc
    return out


def absorption_ratio(C: FloatArray, k: int | None = None) -> float:
    vals = np.sort(np.linalg.eigvalsh(C))[::-1]
    k = k or max(1, len(vals) // 5)
    return float(vals[:k].sum() / vals.sum()) if vals.sum() > 0 else 0.0


@dataclass
class Snapshot:
    start: int
    end: int
    labels: list[str]
    corr: FloatArray
    coords: FloatArray
    stress: float
    mst_edges: list[tuple[int, int, float]]
    clusters: IntArray
    vols: FloatArray
    returns: FloatArray
    absorption: float
    mean_corr: float
    extras: dict[str, Any] = field(default_factory=dict)

    def to_json(self, threshold: float) -> dict[str, Any]:
        n = len(self.labels)
        mst = {(i, j) for i, j, _ in self.mst_edges} | {(j, i) for i, j, _ in self.mst_edges}
        edges: list[dict[str, Any]] = []
        for i in range(n):
            for j in range(i + 1, n):
                rho = float(self.corr[i, j])
                in_mst = (i, j) in mst
                if in_mst or abs(rho) >= threshold:
                    edges.append({"source": i, "target": j, "rho": rho, "mst": in_mst})
        degree = np.zeros(n, dtype=int)
        for e in edges:
            degree[e["source"]] += 1
            degree[e["target"]] += 1
        _, vecs = np.linalg.eigh(np.abs(self.corr))
        centrality = np.abs(vecs[:, -1])
        centrality = centrality / centrality.max() if centrality.max() > 0 else centrality
        return {
            "start": self.start,
            "end": self.end,
            "nodes": [
                {
                    "id": i,
                    "label": self.labels[i],
                    "x": float(self.coords[i, 0]),
                    "y": float(self.coords[i, 1]),
                    "z": float(self.coords[i, 2]),
                    "cluster": int(self.clusters[i]),
                    "vol": float(self.vols[i]),
                    "return": float(self.returns[i]),
                    "degree": int(degree[i]),
                    "centrality": float(centrality[i]),
                }
                for i in range(n)
            ],
            "edges": edges,
            "stats": {
                "absorption_ratio": self.absorption,
                "mean_correlation": self.mean_corr,
                "mds_stress": self.stress,
                "clusters": int(self.clusters.max()) if n else 0,
            },
        }


def snapshot(
    labels: list[str],
    R: FloatArray,
    start: int,
    end: int,
    *,
    ppy: float,
    method: str = "pearson",
    n_clusters: int | None = None,
) -> Snapshot:
    if R.shape[0] < 10:
        raise InsufficientData("network snapshot needs at least 10 common observations")
    C = correlation_matrix(R, method)
    D = mantegna_distance(C)
    np.fill_diagonal(D, 0.0)
    mst = minimum_spanning_tree(np.where(D > 0, D, 1e-12) * (1 - np.eye(len(D)))).tocoo()
    mst_edges = [(int(i), int(j), float(C[i, j])) for i, j in zip(mst.row, mst.col, strict=True)]
    k = n_clusters or max(2, min(6, len(labels) // 3))
    if len(labels) > 2:
        Z = linkage(squareform(D, checks=False), "average")
        clusters = fcluster(Z, t=k, criterion="maxclust").astype(np.int64)
    else:
        clusters = np.ones(len(labels), dtype=np.int64)
    coords, stress = layout_3d(D)
    iu = np.triu_indices(len(labels), 1)
    return Snapshot(
        start=start,
        end=end,
        labels=labels,
        corr=C,
        coords=coords,
        stress=stress,
        mst_edges=mst_edges,
        clusters=clusters,
        vols=R.std(axis=0, ddof=1) * np.sqrt(ppy),
        returns=R.sum(axis=0),
        absorption=absorption_ratio(C),
        mean_corr=float(C[iu].mean()) if len(iu[0]) else 1.0,
    )


def timeline(
    labels: list[str],
    ts: IntArray,
    R: FloatArray,
    *,
    window: int,
    step: int,
    ppy: float,
    method: str = "pearson",
    max_frames: int = 120,
) -> list[Snapshot]:
    """Rolling snapshots (each uses only its own window), aligned frame to frame."""
    T = R.shape[0]
    if window > T:
        raise InsufficientData("not enough common observations for one window")
    ends = list(range(window, T + 1, step))
    if len(ends) > max_frames:
        ends = ends[-max_frames:]
    frames: list[Snapshot] = []
    for e in ends:
        snap = snapshot(labels, R[e - window : e], int(ts[e - window]), int(ts[e - 1]), ppy=ppy, method=method)
        if frames:
            snap.coords = procrustes_align(frames[-1].coords, snap.coords)
        frames.append(snap)
    return frames


def mean_displacement(frames: list[Snapshot]) -> float:
    if len(frames) < 2:
        return 0.0
    return float(np.mean([np.linalg.norm(b.coords - a.coords, axis=1).mean() for a, b in itertools.pairwise(frames)]))
