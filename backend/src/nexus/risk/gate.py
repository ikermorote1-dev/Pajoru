# ruff: noqa: E501  (the checks are sentences a trader reads; they stay on one line)
"""Pre-trade gate: one verdict for an order before it is placed. GO, RESIZE or BLOCK, with the reasons.

The gate joins three things Pajoru already computes for the account:

* the breach simulation with the order added (chance of touching today's floor before the reset, and the
  largest size that keeps it under the trader's limit);
* the risk policy's advice for the next trade, from the account's own trades and today's position;
* today's room to the floor and the order's loss at its stop.

Checks, in order of severity:

1. ``stop``: the order needs a stop. Without one its loss is not capped and nothing can size it. BLOCK.
2. ``room``: a stop-out alone must not take today's room. BLOCK.
3. ``edge``: the trades so far must make money after costs. If not, the only route to the target is
   maximum bets, and the gate says stop, as the Desk does. BLOCK.
4. ``policy_skip``: the policy may advise skipping (near a floor, or nothing to gain). BLOCK.
5. ``breach``: with the order the breach chance must stay under the limit. RESIZE to the largest size that
   does, or BLOCK when no size does.
6. ``policy_size``: the loss at the stop should not exceed the policy's risk by more than 25 %. RESIZE.

The suggested size is the order's size scaled down to satisfy every RESIZE check; the loss at the stop
scales with size (commission and slippage included), so the scaled order passes the room check too.
"""

from __future__ import annotations

import math
from typing import Any

POLICY_TOLERANCE = 1.25


def _round_down(x: float, digits: int = 6) -> float:
    f = float(10**digits)
    return float(math.floor(x * f) / f)


def verdict(
    *,
    size: float,
    loss_at_stop: float | None,
    room: float,
    p_without: float,
    p_with_order: float | None,
    max_size: float | None,
    breach_limit: float,
    policy_state: str | None,
    policy_risk_usd: float | None,
    edge_after_costs_r: float | None,
    own_trades: int,
    assumed_trades: int,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    blocked = False
    scale = 1.0  # the fraction of the order's size every RESIZE check accepts

    def add(cid: str, label: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "label": label, "status": status, "detail": detail})

    if loss_at_stop is None:
        blocked = True
        add("stop", "Stop attached", "fail", "Without a stop the loss is not capped, so no size can be checked.")
    else:
        add("stop", "Stop attached", "pass", f"A stop-out costs ${loss_at_stop:,.2f} with commission and slippage.")
        if loss_at_stop >= room:
            blocked = True
            add(
                "room",
                "Room left today",
                "fail",
                f"A stop-out alone takes ${loss_at_stop:,.2f}; only ${room:,.2f} is left before the floor.",
            )
        else:
            add(
                "room",
                "Room left today",
                "pass",
                f"A stop-out uses {loss_at_stop / room:.0%} of the ${room:,.2f} left today.",
            )

    if edge_after_costs_r is not None:
        source = f"{own_trades} of your trades" + (f" + {assumed_trades} assumed" if assumed_trades else "")
        if edge_after_costs_r <= 0:
            blocked = True
            add(
                "edge",
                "Edge after costs",
                "fail",
                f"{source} lose {abs(edge_after_costs_r):.2f} R a trade after costs. Fix the edge before risking more.",
            )
        else:
            add("edge", "Edge after costs", "pass", f"{source} make +{edge_after_costs_r:.2f} R a trade after costs.")

    # on a losing edge the policy's only route is maximum bets: that is not advice, so its size is not used
    policy_usable = policy_state == "active" and (edge_after_costs_r is not None and edge_after_costs_r > 0)
    if policy_usable and policy_risk_usd is not None and policy_risk_usd <= 0:
        blocked = True
        add(
            "policy_skip",
            "Risk policy",
            "fail",
            "The policy advises skipping this trade from where the account stands.",
        )

    if p_with_order is not None:
        if p_with_order > breach_limit:
            if max_size is not None and max_size > 0 and max_size < size:
                scale = min(scale, max_size / size)
                add(
                    "breach",
                    "Breach before the reset",
                    "resize",
                    f"With the order the chance of touching the floor goes from {p_without:.1%} to {p_with_order:.1%}, above your {breach_limit:.0%} limit; {max_size:g} keeps it under.",
                )
            else:
                blocked = True
                add(
                    "breach",
                    "Breach before the reset",
                    "fail",
                    f"With the order the chance of touching the floor goes from {p_without:.1%} to {p_with_order:.1%}, above your {breach_limit:.0%} limit, and no size of it stays under.",
                )
        else:
            add(
                "breach",
                "Breach before the reset",
                "pass",
                f"{p_without:.1%} now, {p_with_order:.1%} with the order; your limit is {breach_limit:.0%}.",
            )

    if loss_at_stop is not None and policy_usable and policy_risk_usd and policy_risk_usd > 0:
        if loss_at_stop > policy_risk_usd * POLICY_TOLERANCE:
            scale = min(scale, policy_risk_usd / loss_at_stop)
            add(
                "policy_size",
                "Size against the policy",
                "resize",
                f"This order risks ${loss_at_stop:,.2f}; the policy advises ${policy_risk_usd:,.2f} from where you stand.",
            )
        else:
            add(
                "policy_size",
                "Size against the policy",
                "pass",
                f"This order risks ${loss_at_stop:,.2f}; the policy advises ${policy_risk_usd:,.2f}.",
            )

    if blocked:
        decision, suggested = "BLOCK", None
    elif scale < 1.0:
        decision, suggested = "RESIZE", _round_down(size * scale)
        if suggested <= 0:
            decision, suggested = "BLOCK", None
    else:
        decision, suggested = "GO", size
    first_fail = next((c for c in checks if c["status"] == "fail"), None)
    first_resize = next((c for c in checks if c["status"] == "resize"), None)
    headline = (
        f"Do not place it: {first_fail['detail']}"
        if first_fail
        else f"Place {suggested:g} instead of {size:g}. {first_resize['detail']}"
        if decision == "RESIZE" and first_resize
        else "Within your limits and the risk policy."
        if any(c["id"] == "policy_size" for c in checks)
        else "Within your limits: stop, today's room and the breach chance. The risk policy was not consulted."
    )
    return {
        "decision": decision,
        "size": size,
        "suggested_size": suggested,
        "loss_at_suggested": None
        if suggested is None or loss_at_stop is None
        else round(loss_at_stop * suggested / size, 2),
        "headline": headline,
        "checks": checks,
    }
