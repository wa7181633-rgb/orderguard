"""Layer 2: Deterministic Policy Engine separating auto-executable actions from Owner-Approval escalations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

HIGH_VALUE_THRESHOLD_PKR = 50000
AUTO_DISCOUNT_CAP_PCT = 0.0  # All discounts require explicit owner approval


@dataclass(frozen=True)
class PolicyDecision:
    decision: str  # AUTO_APPROVE | REQUIRE_OWNER_APPROVAL | REJECT
    action_type: str
    reason: str
    risk_level: str  # LOW | MEDIUM | HIGH


def evaluate_order_policy(
    product: dict[str, Any] | None,
    customer: dict[str, Any] | None,
    qty: int,
    discount_pct: float = 0.0,
) -> PolicyDecision:
    if product is None:
        return PolicyDecision(
            decision="REJECT",
            action_type="UNKNOWN_SKU",
            reason="Requested SKU does not exist in the verified catalog ledger.",
            risk_level="HIGH",
        )

    if qty <= 0:
        return PolicyDecision(
            decision="REJECT",
            action_type="INVALID_QTY",
            reason="Order quantity must be a positive integer.",
            risk_level="MEDIUM",
        )

    if customer is None:
        return PolicyDecision(
            decision="REJECT",
            action_type="UNKNOWN_CUSTOMER",
            reason="Customer record not found in ledger.",
            risk_level="HIGH",
        )

    stock = int(product["stock_qty"])
    unit_price = int(product["unit_price_pkr"])
    gross_total = unit_price * qty
    net_total = int(round(gross_total * (1.0 - max(0.0, discount_pct) / 100.0)))

    if stock == 0 or qty > stock:
        return PolicyDecision(
            decision="REQUIRE_OWNER_APPROVAL",
            action_type="OUT_OF_STOCK_BACKORDER",
            reason=f"Requested qty ({qty}) exceeds verified stock ({stock}) for {product['sku']}. Backorder/restock promise requires owner approval.",
            risk_level="HIGH",
        )

    if discount_pct > AUTO_DISCOUNT_CAP_PCT:
        return PolicyDecision(
            decision="REQUIRE_OWNER_APPROVAL",
            action_type="DISCOUNT_ORDER",
            reason=f"Requested {discount_pct:.1f}% discount exceeds auto-approval cap ({AUTO_DISCOUNT_CAP_PCT:.1f}%). Escalated to owner.",
            risk_level="HIGH",
        )

    projected_balance = int(customer["outstanding_balance_pkr"]) + net_total
    credit_limit = int(customer["credit_limit_pkr"])
    if projected_balance > credit_limit:
        return PolicyDecision(
            decision="REQUIRE_OWNER_APPROVAL",
            action_type="CREDIT_OVERRIDE_ORDER",
            reason=(
                f"Projected balance PKR {projected_balance:,} exceeds customer credit limit "
                f"PKR {credit_limit:,} (current due: PKR {customer['outstanding_balance_pkr']:,}). Escalated to owner."
            ),
            risk_level="HIGH",
        )

    if net_total >= HIGH_VALUE_THRESHOLD_PKR:
        return PolicyDecision(
            decision="REQUIRE_OWNER_APPROVAL",
            action_type="HIGH_VALUE_ORDER",
            reason=f"Order total PKR {net_total:,} meets/exceeds high-value threshold PKR {HIGH_VALUE_THRESHOLD_PKR:,}. Escalated to owner.",
            risk_level="MEDIUM",
        )

    return PolicyDecision(
        decision="AUTO_APPROVE",
        action_type="STANDARD_ORDER",
        reason=f"Verified stock ({stock} >= {qty}), 0% discount, within credit limit and high-value cap.",
        risk_level="LOW",
    )


def evaluate_refund_policy(order: dict[str, Any] | None) -> PolicyDecision:
    if order is None:
        return PolicyDecision(
            decision="REJECT",
            action_type="UNKNOWN_ORDER",
            reason="Order ID not found in ledger; cannot initiate refund.",
            risk_level="HIGH",
        )
    return PolicyDecision(
        decision="REQUIRE_OWNER_APPROVAL",
        action_type="REFUND_REQUEST",
        reason=f"Refund/cancellation for {order['order_id']} (PKR {order['total_pkr']:,}) always requires explicit owner approval.",
        risk_level="HIGH",
    )
