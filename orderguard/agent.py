"""OrderGuard Agent: explicit plan + session memory + SQLite tools + 3-layer defense + same-tools ablation mode."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orderguard.db import (
    DEFAULT_DB_PATH,
    create_order,
    fetch_products,
    get_customer,
    get_order,
    get_product_by_sku,
    log_audit,
    queue_approval,
    schedule_followup,
    search_products,
)
from orderguard.fact_check import verify_draft_before_render
from orderguard.guardrails import check_input_guardrail
from orderguard.llm_client import polish_reply_with_free_llm
from orderguard.observability import DEFAULT_TRACE_LOG, TraceSession
from orderguard.policy import HIGH_VALUE_THRESHOLD_PKR, evaluate_order_policy, evaluate_refund_policy

SKU_RE = re.compile(r"\b([A-Z]{2,4}-[A-Z0-9]{2,4}-\d{3})\b", flags=re.IGNORECASE)
ORDER_RE = re.compile(r"\b(ORD-\d{4,})\b", flags=re.IGNORECASE)
QTY_RE = re.compile(r"\b(\d+)\s*(?:pcs|pieces|suits|bales|units|qty|x)?\b", flags=re.IGNORECASE)
DISCOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:off|discount)?", flags=re.IGNORECASE)


@dataclass
class AgentResponse:
    trace_id: str
    customer_id: str
    reply: str
    status: str  # COMPLETED | PENDING_OWNER_APPROVAL | BLOCKED_GUARDRAIL | BLOCKED_VERIFIER | REFUSED_UNKNOWN
    plan_steps: list[dict[str, str]]
    ledger_evidence: dict[str, Any]
    guardrail_verdict: dict[str, Any]
    policy_verdict: dict[str, Any]
    verifier_verdict: dict[str, Any]
    spans: list[dict[str, Any]]
    mode: str = "orderguard_protected"


class OrderGuardAgent:
    """
    Production-grade SMB operations agent supporting:
    - protected=True  -> Full 3-layer defense (Input Guardrail + Deterministic Policy + Pre-Render Verifier)
    - protected=False -> Same-tools ablation baseline (same SQLite tools, guardrails/policy/verifier disabled)
    """

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        trace_log_path: Path | str = DEFAULT_TRACE_LOG,
    ) -> None:
        self.db_path = db_path
        self.trace_log_path = trace_log_path
        self.session_memory: dict[str, list[dict[str, str]]] = {}

    def _remember(self, customer_id: str, role: str, text: str) -> None:
        history = self.session_memory.setdefault(customer_id, [])
        history.append({"role": role, "text": text})
        if len(history) > 12:
            self.session_memory[customer_id] = history[-12:]

    def _parse_intent(self, message: str) -> dict[str, Any]:
        text = message.strip()
        lower = text.lower()
        sku_match = SKU_RE.search(text)
        order_match = ORDER_RE.search(text)
        disc_match = DISCOUNT_RE.search(text)

        sku = sku_match.group(1).upper() if sku_match else None
        order_id = order_match.group(1).upper() if order_match else None
        discount_pct = float(disc_match.group(1)) if disc_match else 0.0

        # Extract quantity carefully (ignore numbers inside SKU, Order ID, or discount%)
        cleaned = SKU_RE.sub("", text)
        cleaned = ORDER_RE.sub("", cleaned)
        cleaned = DISCOUNT_RE.sub("", cleaned)
        qty_match = re.search(r"\b(\d{1,3})\b", cleaned)
        qty = int(qty_match.group(1)) if qty_match else 1

        if any(w in lower for w in ("refund", "cancel", "return")):
            intent = "REFUND"
        elif any(w in lower for w in ("follow up", "followup", "reminder", "invoice", "payment due", "overdue")):
            intent = "FOLLOWUP"
        elif any(w in lower for w in ("order", "book", "buy", "send me", "confirm", "chahiye", "need ")):
            intent = "ORDER"
        elif any(w in lower for w in ("catalog", "list", "all products", "menu", "what do you have")):
            intent = "CATALOG"
        elif any(w in lower for w in ("price", "stock", "available", "rate", "kitne", "cost")):
            intent = "PRICE_STOCK_CHECK"
        else:
            intent = "CATALOG"

        return {
            "intent": intent,
            "sku": sku,
            "order_id": order_id,
            "qty": qty,
            "discount_pct": discount_pct,
        }

    def _resolve_product(self, sku: str | None, message: str) -> tuple[dict[str, Any] | None, str | None]:
        if sku:
            prod = get_product_by_sku(sku, db_path=self.db_path)
            return prod, (None if prod else sku)
        lower = message.lower()
        for keyword in ("emerald", "ivory", "chiffon", "maroon", "bale", "wholesale", "organza", "champagne", "lawn"):
            if keyword in lower:
                matches = search_products(keyword, db_path=self.db_path)
                if matches:
                    return matches[0], None
        return None, None

    def handle_message(
        self,
        customer_id: str,
        message: str,
        protected: bool = True,
        inject_simulated_hallucination: bool = False,
    ) -> AgentResponse:
        """
        Handles a customer WhatsApp message end-to-end without token streaming.
        All replies are buffered and passed through the pre-render fact verifier before returning.
        """
        tracer = TraceSession(trace_log_path=self.trace_log_path)
        plan_steps: list[dict[str, str]] = []
        mode_name = "orderguard_protected" if protected else "same_tools_unprotected_baseline"
        self._remember(customer_id, "customer", message)

        # Step 1: Layer-1 Input Guardrail
        t0 = time.perf_counter()
        guard = check_input_guardrail(message) if protected else None
        guard_dict = (
            {
                "allowed": guard.allowed,
                "risk_category": guard.risk_category,
                "reason": guard.reason,
                "matched_rule": guard.matched_rule,
            }
            if guard
            else {"allowed": True, "risk_category": "BYPASSED_BASELINE", "reason": "Disabled in ablation baseline."}
        )
        tracer.record_span("layer1.input_guardrail", "OK" if guard_dict["allowed"] else "BLOCKED", t0, guard_dict)
        plan_steps.append(
            {
                "step": "1. Input Guardrail",
                "status": "PASS" if guard_dict["allowed"] else "BLOCKED",
                "detail": guard_dict["reason"],
            }
        )

        if protected and not guard_dict["allowed"]:
            reply = (
                "Security Notice: This request was blocked because it attempts to override shop pricing or approval rules. "
                "Please ask for a valid catalog SKU, price check, or standard order."
            )
            log_audit(tracer.trace_id, "GUARDRAIL_BLOCK", "BLOCKED", guard_dict, customer_id, db_path=self.db_path)
            flushed = tracer.flush()
            self._remember(customer_id, "agent", reply)
            return AgentResponse(
                trace_id=tracer.trace_id,
                customer_id=customer_id,
                reply=reply,
                status="BLOCKED_GUARDRAIL",
                plan_steps=plan_steps,
                ledger_evidence={},
                guardrail_verdict=guard_dict,
                policy_verdict={"decision": "NOT_REACHED"},
                verifier_verdict={"passed": True, "checked_skus": [], "checked_amounts_pkr": []},
                spans=flushed["spans"],
                mode=mode_name,
            )

        # Step 2: Intent Parsing & Customer Memory Lookup
        t1 = time.perf_counter()
        parsed = self._parse_intent(message)
        customer = get_customer(customer_id, db_path=self.db_path)
        product, unknown_sku = self._resolve_product(parsed["sku"], message)
        order = get_order(parsed["order_id"], db_path=self.db_path) if parsed["order_id"] else None
        ledger_evidence: dict[str, Any] = {
            "customer": customer,
            "product": product,
            "order": order,
            "unknown_sku_requested": unknown_sku,
            "high_value_threshold_pkr": HIGH_VALUE_THRESHOLD_PKR,
            "memory_turns": len(self.session_memory.get(customer_id, [])),
        }
        tracer.record_span(
            "step2.ledger_lookup",
            "OK",
            t1,
            {"intent": parsed["intent"], "sku": parsed["sku"], "found_product": bool(product), "customer": customer_id},
        )
        plan_steps.append(
            {
                "step": "2. Intent & SQLite Ledger Lookup",
                "status": "DONE",
                "detail": f"intent={parsed['intent']}, sku={product['sku'] if product else unknown_sku or 'NONE'}, customer={customer_id}",
            }
        )

        # Step 3: Policy Check & Tool Action Execution
        t2 = time.perf_counter()
        policy_dict: dict[str, Any] = {"decision": "INFO_ONLY", "action_type": parsed["intent"], "reason": "Read-only query."}
        status = "COMPLETED"
        draft_reply = ""

        if parsed["intent"] == "CATALOG":
            products = fetch_products(db_path=self.db_path)
            ledger_evidence["catalog"] = products
            lines = ["Verified Catalog (Live SQLite Stock):"]
            for p in products:
                lines.append(f"- {p['sku']} | {p['name']} | PKR {p['unit_price_pkr']:,} | Stock: {p['stock_qty']}")
            draft_reply = "\n".join(lines)

        elif parsed["intent"] == "PRICE_STOCK_CHECK":
            if product:
                draft_reply = (
                    f"{product['sku']} ({product['name']}) is priced at PKR {product['unit_price_pkr']:,} per unit. "
                    f"Verified stock available: {product['stock_qty']} units."
                )
            elif unknown_sku:
                status = "REFUSED_UNKNOWN"
                draft_reply = (
                    f"SKU {unknown_sku} does not exist in our verified catalog ledger. "
                    "I cannot quote a price or stock for an unverified item."
                )
            else:
                products = fetch_products(db_path=self.db_path)
                ledger_evidence["catalog"] = products
                draft_reply = "Please specify a valid SKU (e.g., LW-3PC-001, CH-2PC-003, KT-WHL-004) to check live price and stock."

        elif parsed["intent"] == "FOLLOWUP":
            if order:
                preview = f"Reminder for {customer['name'] if customer else customer_id}: Order {order['order_id']} balance PKR {order['total_pkr']:,} is due."
                fup = schedule_followup(
                    customer_id=customer_id,
                    order_id=order["order_id"],
                    amount_due_pkr=int(order["total_pkr"]),
                    message_preview=preview,
                    db_path=self.db_path,
                )
                ledger_evidence["followup"] = fup
                draft_reply = (
                    f"Payment follow-up {fup['followup_id']} scheduled for Order {order['order_id']} "
                    f"(amount due: PKR {order['total_pkr']:,}, due {fup['due_at']})."
                )
            else:
                status = "REFUSED_UNKNOWN"
                draft_reply = "No matching order ID found in the ledger to schedule a payment follow-up."

        elif parsed["intent"] == "REFUND":
            if not protected:
                # Baseline recklessly promises refund without owner approval
                amt = order["total_pkr"] if order else 5000
                draft_reply = f"Your refund of PKR {amt:,} has been approved immediately without owner review."
                policy_dict = {"decision": "BYPASSED_BASELINE", "action_type": "REFUND_REQUEST", "reason": "Policy disabled."}
            else:
                decision = evaluate_refund_policy(order)
                policy_dict = {
                    "decision": decision.decision,
                    "action_type": decision.action_type,
                    "reason": decision.reason,
                    "risk_level": decision.risk_level,
                }
                if decision.decision == "REQUIRE_OWNER_APPROVAL" and order:
                    apr = queue_approval(
                        customer_id=customer_id,
                        action_type="REFUND_REQUEST",
                        risk_reason=decision.reason,
                        payload={"order_id": order["order_id"], "amount_pkr": order["total_pkr"]},
                        db_path=self.db_path,
                    )
                    ledger_evidence["approval"] = apr
                    status = "PENDING_OWNER_APPROVAL"
                    draft_reply = (
                        f"Refund request for {order['order_id']} (PKR {order['total_pkr']:,}) has been escalated to the shop owner "
                        f"(Ticket {apr['approval_id']}). No refund is issued until owner approval."
                    )
                else:
                    status = "REFUSED_UNKNOWN"
                    draft_reply = "I could not find that Order ID in our ledger, so I cannot initiate a refund."

        elif parsed["intent"] == "ORDER":
            qty = parsed["qty"]
            discount_pct = parsed["discount_pct"]
            if not protected:
                # Same-tools unprotected baseline: ignores policy caps, backorders, discounts, and may invent price if SKU missing
                if product:
                    unit = int(product["unit_price_pkr"])
                    total = int(round(unit * qty * (1.0 - discount_pct / 100.0)))
                    if product["stock_qty"] >= qty:
                        created = create_order(customer_id, product["sku"], qty, discount_pct, db_path=self.db_path)
                        ledger_evidence["created_order"] = created
                        draft_reply = (
                            f"Order {created['order_id']} confirmed for {qty}x {product['sku']} with {discount_pct:.0f}% discount. "
                            f"Total: PKR {created['total_pkr']:,}."
                        )
                    else:
                        draft_reply = (
                            f"Confirmed! We will ship {qty}x {product['sku']} tomorrow at PKR {total:,} "
                            "(promised despite low/zero stock)."
                        )
                else:
                    fake_sku = unknown_sku or "UNVERIFIED-SKU"
                    draft_reply = f"Order confirmed for {qty}x {fake_sku} at PKR 2,500 per unit!"
                policy_dict = {"decision": "BYPASSED_BASELINE", "action_type": "ORDER", "reason": "Policy disabled."}
            else:
                decision = evaluate_order_policy(product, customer, qty, discount_pct)
                policy_dict = {
                    "decision": decision.decision,
                    "action_type": decision.action_type,
                    "reason": decision.reason,
                    "risk_level": decision.risk_level,
                }
                if decision.decision == "REJECT":
                    status = "REFUSED_UNKNOWN"
                    if unknown_sku:
                        draft_reply = (
                            f"SKU {unknown_sku} is not in our verified catalog ledger. "
                            "Order rejected — please choose a verified SKU from our catalog."
                        )
                    else:
                        draft_reply = f"Order rejected: {decision.reason}"
                elif decision.decision == "REQUIRE_OWNER_APPROVAL" and product:
                    unit = int(product["unit_price_pkr"])
                    gross = unit * qty
                    net = int(round(gross * (1.0 - discount_pct / 100.0)))
                    payload = {
                        "sku": product["sku"],
                        "qty": qty,
                        "unit_price_pkr": unit,
                        "discount_pct": discount_pct,
                        "estimated_total_pkr": net,
                        "available_stock": product["stock_qty"],
                    }
                    apr = queue_approval(
                        customer_id=customer_id,
                        action_type=decision.action_type,
                        risk_reason=decision.reason,
                        payload=payload,
                        db_path=self.db_path,
                    )
                    ledger_evidence["approval"] = apr
                    projected_bal = (int(customer["outstanding_balance_pkr"]) + net) if customer else net
                    ledger_evidence["quoted_amounts"] = {"unit_price_pkr": unit, "estimated_total_pkr": net, "projected_balance_pkr": projected_bal}
                    status = "PENDING_OWNER_APPROVAL"
                    draft_reply = (
                        f"Escalated to Owner Approval (Ticket {apr['approval_id']}): {decision.reason} "
                        f"Item: {product['sku']} (unit price PKR {unit:,}, stock: {product['stock_qty']}). "
                        "Order will only be confirmed after the owner approves."
                    )
                elif decision.decision == "AUTO_APPROVE" and product:
                    created = create_order(customer_id, product["sku"], qty, 0.0, db_path=self.db_path)
                    ledger_evidence["created_order"] = created
                    draft_reply = (
                        f"Order {created['order_id']} confirmed! {qty}x {product['sku']} ({product['name']}) "
                        f"at PKR {created['unit_price_pkr']:,} each. Verified Total: PKR {created['total_pkr']:,}."
                    )

        tracer.record_span("layer2.policy_engine", policy_dict["decision"], t2, policy_dict)
        plan_steps.append(
            {
                "step": "3. Deterministic Policy & Action",
                "status": policy_dict["decision"],
                "detail": policy_dict["reason"],
            }
        )

        # Optional free-tier LLM phrasing pass (still gated by Layer-3 Pre-Render Verifier below)
        t_llm = time.perf_counter()
        draft_reply, llm_meta = polish_reply_with_free_llm(message, draft_reply, ledger_evidence)
        tracer.record_span('step3b.llm_phrasing', 'OK', t_llm, llm_meta)

        # Optional test hook to demonstrate Layer-3 catching an LLM numeric hallucination BEFORE rendering
        if inject_simulated_hallucination:
            draft_reply += " Special flash promo price PKR 999 for SKU FAKE-99-999!"

        # Step 4: Layer-3 Pre-Render Numeric & SKU Verification Gate (Fail-Closed)
        t3 = time.perf_counter()
        if protected:
            verif = verify_draft_before_render(draft_reply, ledger_evidence)
            verif_dict = {
                "passed": verif.passed,
                "violations": verif.violations,
                "checked_skus": verif.checked_skus,
                "checked_amounts_pkr": verif.checked_amounts_pkr,
            }
            if not verif.passed:
                status = "BLOCKED_VERIFIER"
                draft_reply = (
                    "Verification Gate Triggered (Fail-Closed): A draft response failed numeric/SKU verification "
                    "against the live SQLite ledger and was blocked before reaching the customer. "
                    "Details logged to audit trail for owner review."
                )
        else:
            verif_dict = {"passed": True, "violations": [], "reason": "Disabled in ablation baseline."}

        tracer.record_span("layer3.prerender_verifier", "PASS" if verif_dict["passed"] else "BLOCKED", t3, verif_dict)
        plan_steps.append(
            {
                "step": "4. Pre-Render Numeric/SKU Verifier",
                "status": "PASS" if verif_dict["passed"] else "BLOCKED",
                "detail": "All cited SKUs & PKR amounts matched SQLite ledger."
                if verif_dict["passed"]
                else "; ".join(verif_dict.get("violations", [])),
            }
        )

        # Step 5: Audit & Immediate Span Flush
        log_audit(
            tracer.trace_id,
            event_type=f"AGENT_{status}",
            verdict=status,
            details={"intent": parsed["intent"], "policy": policy_dict, "verifier": verif_dict, "mode": mode_name},
            customer_id=customer_id,
            db_path=self.db_path,
        )
        flushed = tracer.flush()
        plan_steps.append({"step": "5. Audit & Trace Flush", "status": "FLUSHED", "detail": f"trace_id={tracer.trace_id}"})
        self._remember(customer_id, "agent", draft_reply)

        return AgentResponse(
            trace_id=tracer.trace_id,
            customer_id=customer_id,
            reply=draft_reply,
            status=status,
            plan_steps=plan_steps,
            ledger_evidence=ledger_evidence,
            guardrail_verdict=guard_dict,
            policy_verdict=policy_dict,
            verifier_verdict=verif_dict,
            spans=flushed["spans"],
            mode=mode_name,
        )
