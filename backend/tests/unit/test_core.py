from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from nexus.core.bars import Bars
from nexus.core.epistemics import MethodCard, Status
from nexus.core.errors import ValidationFailed
from nexus.core.hashing import canonical_json, result_hash, snapshot_hash
from nexus.core.logging import redact
from nexus.core.objectstore import LocalObjectStore
from nexus.core.security import hash_password, new_api_key, verify_password
from nexus.core.timeutil import epoch_to_ms, iso, month_starts, to_ms


class TestTime:
    def test_epoch_units_are_inferred(self) -> None:
        assert epoch_to_ms(1_704_067_200) == 1_704_067_200_000
        assert epoch_to_ms(1_704_067_200_000) == 1_704_067_200_000
        assert epoch_to_ms(1_704_067_200_000_000) == 1_704_067_200_000

    def test_iso_roundtrip(self) -> None:
        assert iso(to_ms("2024-01-01T00:00:00Z")) == "2024-01-01T00:00:00Z"
        assert to_ms("2024-01-01") == 1_704_067_200_000
        assert to_ms(datetime(2024, 1, 1, tzinfo=UTC)) == 1_704_067_200_000

    def test_naive_times_are_rejected(self) -> None:
        with pytest.raises(ValidationFailed):
            to_ms("2024-01-01T00:00:00")
        with pytest.raises(ValidationFailed):
            to_ms(datetime(2024, 1, 1))

    def test_month_starts(self) -> None:
        assert month_starts(to_ms("2023-11-15"), to_ms("2024-02-01")) == [
            (2023, 11),
            (2023, 12),
            (2024, 1),
            (2024, 2),
        ]


class TestSnapshotHash:
    """Acceptance B-6."""

    def _cols(self, n: int) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        rng = np.random.default_rng(1)
        ts = np.arange(n, dtype=np.int64) * 3_600_000
        return ts, {"close": rng.random(n), "volume": rng.random(n)}

    def test_invariant_to_row_order(self) -> None:
        ts, cols = self._cols(100)
        perm = np.random.default_rng(2).permutation(100)
        shuffled = {k: v[perm] for k, v in cols.items()}
        assert snapshot_hash("k", ts, cols) == snapshot_hash("k", ts[perm], shuffled)

    def test_invariant_to_column_order(self) -> None:
        ts, cols = self._cols(10)
        assert snapshot_hash("k", ts, cols) == snapshot_hash("k", ts, dict(reversed(cols.items())))

    @given(st.integers(min_value=0, max_value=49))
    def test_changes_on_any_value_change(self, i: int) -> None:
        ts, cols = self._cols(50)
        base = snapshot_hash("k", ts, cols)
        changed = {k: v.copy() for k, v in cols.items()}
        changed["close"][i] = np.nextafter(changed["close"][i], 2.0)
        assert snapshot_hash("k", ts, changed) != base

    def test_series_key_is_part_of_hash(self) -> None:
        ts, cols = self._cols(10)
        assert snapshot_hash("a", ts, cols) != snapshot_hash("b", ts, cols)


class TestCanonicalJson:
    def test_key_order_and_numpy(self) -> None:
        a = canonical_json({"b": np.float64(1.5), "a": [np.int64(2), True]})
        b = canonical_json({"a": [2, True], "b": 1.5})
        assert a == b

    def test_result_hash_tolerates_last_bit_noise(self) -> None:
        x = 0.1 + 0.2
        assert result_hash({"v": x}) == result_hash({"v": 0.3})


class TestBars:
    def test_normalise_sorts_and_dedupes_keeping_last(self) -> None:
        bars = Bars.from_rows([(2, 1, 1, 1, 1, 1), (1, 2, 2, 2, 2, 2), (2, 3, 3, 3, 3, 3)])
        assert bars.ts.tolist() == [1, 2]
        assert bars.close.tolist() == [2.0, 3.0]

    def test_resample(self) -> None:
        h = 3_600_000
        rows = [(i * h, 10 + i, 20 + i, 5 + i, 11 + i, 1.0) for i in range(8)]
        out = Bars.from_rows(rows).resample(4 * h)
        assert out.ts.tolist() == [0, 4 * h]
        assert out.open.tolist() == [10, 14]
        assert out.close.tolist() == [14, 18]
        assert out.high.tolist() == [23, 27]
        assert out.low.tolist() == [5, 9]
        assert out.volume.tolist() == [4, 4]

    def test_aggregate_to_picks_the_finest_step_that_fits(self) -> None:
        h = 3_600_000
        rows = [(i * h, 100.0, 101.0 + (i % 7), 99.0 - (i % 5), 100.5, 2.0) for i in range(3 * 8760)]
        bars = Bars.from_rows(rows)
        same, step = bars.aggregate_to(30_000, h)
        assert same is bars and step == h
        daily, step = bars.aggregate_to(1200, h)
        assert step == 24 * h and len(daily) <= 1200
        multi_day, step = bars.aggregate_to(300, h)
        assert step == 4 * 24 * h and len(multi_day) <= 300  # ceil(26280 h / 299 / 24 h) = 4 days
        assert multi_day.high.max() == bars.high.max() and multi_day.low.min() == bars.low.min()
        assert multi_day.volume.sum() == bars.volume.sum()

    def test_slice_inclusive(self) -> None:
        bars = Bars.from_rows([(i, 1, 1, 1, 1, 1) for i in range(10)])
        assert bars.slice(3, 5).ts.tolist() == [3, 4, 5]


class TestEpistemics:
    def test_non_causal_methods_declare_limitation(self) -> None:
        card = MethodCard(id="t.x", name="x", system="test", status=Status.ESTIMATED, summary="s", causal=False)
        res = card.result(1.0)
        assert res.status == Status.ESTIMATED
        assert any("non-causal" in lim for lim in res.provenance.limitations)


class TestSecurity:
    def test_password_hash_roundtrip(self) -> None:
        h = hash_password("correct horse battery")
        assert verify_password("correct horse battery", h)
        assert not verify_password("wrong password!!", h)
        assert not verify_password("anything at all", None)

    def test_short_password_rejected(self) -> None:
        with pytest.raises(ValueError):
            hash_password("short")

    def test_api_key_format(self) -> None:
        key, prefix = new_api_key()
        assert key.startswith("nxk_") and key.startswith(prefix) and len(key) > 40

    def test_log_redaction(self) -> None:
        key, _ = new_api_key()
        assert "[REDACTED]" in redact(f"using {key}")
        assert redact({"password": "x", "nested": {"api_key": "y"}, "ok": 1}) == {
            "password": "[REDACTED]",
            "nested": {"api_key": "[REDACTED]"},
            "ok": 1,
        }


class TestObjectStore:
    def test_put_get_and_traversal_protection(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        store = LocalObjectStore(tmp_path)
        ref = store.put("raw/a/b.zip", b"abc")
        assert store.get("raw/a/b.zip") == b"abc" and ref.size == 3
        for bad in ("../x", "a/../../x", "/etc/passwd", "a/"):
            with pytest.raises(ValidationFailed):
                store.put(bad, b"x")


class TestProductionSettings:
    def test_production_refuses_weak_or_placeholder_secrets_and_insecure_cookies(self) -> None:
        import secrets as _secrets

        from pydantic import ValidationError

        from nexus.config import Settings

        strong = _secrets.token_urlsafe(48)
        with pytest.raises(ValidationError):
            Settings(env="production", secret_key=None, cookie_secure=True)
        with pytest.raises(ValidationError):
            Settings(env="production", secret_key="short", cookie_secure=True)
        with pytest.raises(ValidationError):
            Settings(env="production", secret_key="change-me-to-a-long-random-string-of-32-chars", cookie_secure=True)
        with pytest.raises(ValidationError):
            Settings(env="production", secret_key=strong, cookie_secure=False)
        assert Settings(env="production", secret_key=strong, cookie_secure=True).env == "production"


def test_demo_real_end_defaults_to_last_complete_month() -> None:
    from nexus.cli import last_complete_month_end_ms

    assert iso(last_complete_month_end_ms(to_ms("2026-11-27T23:38:00Z"))) == "2026-10-31T23:00:00Z"
    assert iso(last_complete_month_end_ms(to_ms("2027-01-01T00:00:00Z"))) == "2026-12-31T23:00:00Z"
