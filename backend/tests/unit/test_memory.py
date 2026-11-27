"""Acceptance E-2 (search ranking) for Market Memory."""

from __future__ import annotations

from nexus.memory.search import HybridIndex, tokenize

CORPUS = [
    "GARCH volatility clustering on BTC hourly returns: persistence 0.97",
    "Funding rate carry strategy on ETH perpetuals with walk-forward validation",
    "Correlation network of crypto assets during the March 2020 crash",
    "Event study of FOMC statements on Bitcoin volatility",
    "Notes on drawdown limits for a prop firm evaluation account",
    "Volatility regimes detected by a hidden Markov model",
    "Lead-lag relationship between BTC and SOL returns",
]


def test_tokenizer_normalises_plurals_and_stopwords() -> None:
    assert tokenize("The Volatilities of returns") == ["volatility", "return"]


def test_exact_title_ranks_first() -> None:
    idx = HybridIndex(CORPUS)
    for i, doc in enumerate(CORPUS):
        hits = idx.search(doc, k=3)
        assert hits[0].index == i


def test_semantic_component_finds_related_documents() -> None:
    idx = HybridIndex(CORPUS * 3)  # repeat to give the SVD some co-occurrence structure
    hits = idx.search("volatility", k=21)
    distinct: list[int] = []
    for h in hits:
        d = h.index % len(CORPUS)
        if d not in distinct:
            distinct.append(d)
    assert set(distinct[:3]) == {0, 3, 5}  # the three documents about volatility come first


def test_empty_and_unknown_queries() -> None:
    idx = HybridIndex(CORPUS)
    assert idx.search("") == []
    assert idx.search("zzzzqqq") == []
    assert HybridIndex([]).search("anything") == []
