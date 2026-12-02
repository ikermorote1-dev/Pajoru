from __future__ import annotations

from typing import Any

import pytest

from nexus.risk.gate import verdict


def run(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        size=1.0,
        loss_at_stop=500.0,
        room=4_000.0,
        p_without=0.01,
        p_with_order=0.02,
        max_size=3.0,
        breach_limit=0.05,
        policy_state="active",
        policy_risk_usd=500.0,
        edge_after_costs_r=0.1,
        own_trades=25,
        assumed_trades=0,
    )
    return verdict(**(base | kw))


def status(v: dict[str, Any], cid: str) -> str:
    return next(c["status"] for c in v["checks"] if c["id"] == cid)


def test_go_when_every_check_passes() -> None:
    v = run()
    assert v["decision"] == "GO" and v["suggested_size"] == 1.0
    assert all(c["status"] == "pass" for c in v["checks"])


@pytest.mark.parametrize(
    ("kw", "check"),
    [
        ({"loss_at_stop": None}, "stop"),
        ({"loss_at_stop": 4_000.0}, "room"),
        ({"edge_after_costs_r": -0.2}, "edge"),
        ({"policy_risk_usd": 0.0}, "policy_skip"),
        ({"p_with_order": 0.2, "max_size": 0.0}, "breach"),
    ],
)
def test_each_hard_failure_blocks(kw: dict[str, Any], check: str) -> None:
    v = run(**kw)
    assert v["decision"] == "BLOCK" and v["suggested_size"] is None
    assert status(v, check) == "fail" and v["headline"].startswith("Do not place it")


def test_breach_over_the_limit_resizes_to_the_largest_safe_size() -> None:
    v = run(size=2.0, loss_at_stop=500.0, p_with_order=0.09, max_size=1.2, policy_risk_usd=1_000.0)
    assert v["decision"] == "RESIZE" and v["suggested_size"] == pytest.approx(1.2)
    assert status(v, "breach") == "resize"


def test_size_above_the_policy_resizes_to_the_policys_risk() -> None:
    v = run(loss_at_stop=1_000.0, policy_risk_usd=400.0)
    assert v["decision"] == "RESIZE" and v["suggested_size"] == pytest.approx(0.4)
    assert v["loss_at_suggested"] == pytest.approx(400.0)
    # within 25 % of the policy is accepted as it is
    assert run(loss_at_stop=600.0, policy_risk_usd=500.0)["decision"] == "GO"


def test_the_tighter_resize_wins() -> None:
    v = run(size=2.0, loss_at_stop=1_000.0, p_with_order=0.09, max_size=1.5, policy_risk_usd=250.0)
    assert v["suggested_size"] == pytest.approx(0.5)  # policy: 250 / 1000 of 2.0, tighter than 1.5


def test_a_losing_edge_never_sizes_from_the_policys_bold_bet() -> None:
    v = run(edge_after_costs_r=-0.3, policy_risk_usd=3_000.0, loss_at_stop=600.0)
    assert v["decision"] == "BLOCK"
    assert not any(c["id"] == "policy_size" for c in v["checks"])


def test_limits_only_mode_ignores_the_edge() -> None:
    v = run(edge_after_costs_r=None, policy_state=None, policy_risk_usd=None)
    assert v["decision"] == "GO" and {c["id"] for c in v["checks"]} == {"stop", "room", "breach"}
    assert "not consulted" in v["headline"]
