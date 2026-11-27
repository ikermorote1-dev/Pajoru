"""Hybrid search for Market Memory (System 09): BM25 (lexical) + LSA (latent semantic).

LSA is a TF-IDF matrix reduced with a truncated SVD; it captures co-occurrence structure
("volatility" ~ "variance" ~ "GARCH") without any external model or network call.
Neural embeddings can be added through the LLM provider layer; they are optional.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import svds

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_\-\.]*[a-z0-9]|[a-z0-9]")
STOPWORDS = frozenset(
    (
        "a an and are as at be by for from has have in is it its of on or that the this to was were will with "
        "not no but if into than then there these those which who what when where how all any can our your"
    ).split()
)


def tokenize(text: str) -> list[str]:
    toks = [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS and len(t) > 1]
    out = []
    for tok in toks:  # light, deterministic normalisation of plurals
        norm = tok
        if len(tok) > 4 and tok.endswith("ies"):
            norm = tok[:-3] + "y"
        elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            norm = tok[:-1]
        out.append(norm)
    return out


@dataclass(frozen=True)
class Hit:
    index: int
    score: float
    bm25: float
    semantic: float


class HybridIndex:
    def __init__(self, documents: list[str], *, k1: float = 1.5, b: float = 0.75, rank: int = 64) -> None:
        self.docs = [tokenize(d) for d in documents]
        self.n = len(self.docs)
        self.k1, self.b = k1, b
        self.vocab: dict[str, int] = {}
        for d in self.docs:
            for t in d:
                self.vocab.setdefault(t, len(self.vocab))
        self.df = Counter(t for d in self.docs for t in set(d))
        self.avgdl = sum(len(d) for d in self.docs) / self.n if self.n else 0.0
        self.tf = [Counter(d) for d in self.docs]
        self._lsa(rank)

    def idf(self, t: str) -> float:
        df = self.df.get(t, 0)
        return math.log(1 + (self.n - df + 0.5) / (df + 0.5))

    def _lsa(self, rank: int) -> None:
        self.doc_vecs: np.ndarray | None = None
        if self.n < 3 or len(self.vocab) < 3:
            return
        rows, cols, vals = [], [], []
        for i, tf in enumerate(self.tf):
            for t, c in tf.items():
                rows.append(i)
                cols.append(self.vocab[t])
                vals.append((1 + math.log(c)) * self.idf(t))
        X = csr_matrix((vals, (rows, cols)), shape=(self.n, len(self.vocab)))
        k = max(1, min(rank, min(X.shape) - 1))
        u, sigma, vt = svds(X, k=k, random_state=0)
        self.term_proj = vt.T  # (V, k)
        self.sigma = sigma
        dv = u * sigma
        norms = np.linalg.norm(dv, axis=1, keepdims=True)
        self.doc_vecs = dv / np.where(norms == 0, 1, norms)

    def _bm25(self, q: list[str]) -> np.ndarray:
        scores = np.zeros(self.n)
        for i, tf in enumerate(self.tf):
            dl = len(self.docs[i])
            s = 0.0
            for t in q:
                f = tf.get(t, 0)
                if f:
                    s += self.idf(t) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            scores[i] = s
        return scores

    def _semantic(self, q: list[str]) -> np.ndarray:
        if self.doc_vecs is None:
            return np.zeros(self.n)
        qv = np.zeros(len(self.vocab))
        for t, c in Counter(q).items():
            if t in self.vocab:
                qv[self.vocab[t]] = (1 + math.log(c)) * self.idf(t)
        proj = qv @ self.term_proj
        norm = np.linalg.norm(proj)
        if norm == 0:
            return np.zeros(self.n)
        out: np.ndarray = self.doc_vecs @ (proj / norm)
        return out

    def search(self, query: str, k: int = 20, *, weight_semantic: float = 0.4) -> list[Hit]:
        if self.n == 0:
            return []
        q = tokenize(query)
        if not q:
            return []
        bm = self._bm25(q)
        sem = np.clip(self._semantic(q), 0, None)
        bm_n = bm / bm.max() if bm.max() > 0 else bm
        score = (1 - weight_semantic) * bm_n + weight_semantic * sem
        order = np.argsort(-score)[:k]
        return [Hit(int(i), float(score[i]), float(bm[i]), float(sem[i])) for i in order if score[i] > 0]
