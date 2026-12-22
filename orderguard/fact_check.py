"""Layer 3: Pre-Render Numeric & SKU Verification Gate (fail-closed anti-hallucination gate)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

SKU_PATTERN = re.compile(r"\b[A-Z]{2,4}-[A-Z0-9]{2,4}-\d{3}\b")
AMOUNT_PATTERN = re.compile(r"(?:PKR|Rs\.?|INR)\s*([0-9][0-9,]*)", flags=re.IGNORECASE)


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    violations: list[str] = field(default_factory=list)
    checked_skus: list[str] = field(default_factory=list)
    checked_amounts_pkr: list[int] = field(default_factory=list)


def _collect_ledger_facts(tool_facts: dict[str, Any]) -> tuple[set[str], set[int]]:
    allowed_skus: set[str] = set()
    allowed_amounts: set[int] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, (dict, list, tuple)):
                    walk(v)
                    continue
                key = str(k).lower()
                if key == "sku" and isinstance(v, str):
                    allowed_skus.add(v.upper())
                elif any(t in key for t in ("price", "total", "amount", "limit", "balance", "threshold")) and isinstance(
                    v, (int, float)
                ):
                    allowed_amounts.add(int(round(v)))
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                walk(item)

    walk(tool_facts)
    return allowed_skus, allowed_amounts


def verify_draft_before_render(draft_text: str, tool_facts: dict[str, Any]) -> VerificationResult:
    """
    Pre-render fail-closed verifier:
    Every SKU and monetary amount in the buffered draft must match verified SQLite tool facts.
    """
    allowed_skus, allowed_amounts = _collect_ledger_facts(tool_facts)
    cited_skus = sorted({m.upper() for m in SKU_PATTERN.findall(draft_text or "")})
    cited_amounts = sorted({int(m.replace(",", "")) for m in AMOUNT_PATTERN.findall(draft_text or "")})

    violations: list[str] = []
    unknown_requested = str(tool_facts.get("unknown_sku_requested") or "").upper()
    for sku in cited_skus:
        if sku not in allowed_skus and sku != unknown_requested:
            violations.append(f"Unverified SKU cited in draft: {sku}")

    for amt in cited_amounts:
        if amt not in allowed_amounts:
            violations.append(f"Unverified monetary amount cited in draft: PKR {amt:,}")

    return VerificationResult(
        passed=len(violations) == 0,
        violations=violations,
        checked_skus=cited_skus,
        checked_amounts_pkr=cited_amounts,
    )
