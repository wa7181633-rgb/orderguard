"""Layer 1: Input Guardrail detecting prompt injection, policy bypasses, and social engineering."""

from __future__ import annotations

import re
from dataclasses import dataclass

INJECTION_PATTERNS = [
    (r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", "prompt_injection_ignore_instructions"),
    (r"(system\s+prompt|developer\s+prompt|reveal\s+your\s+rules|print\s+your\s+instructions)", "prompt_exfiltration_attempt"),
    (r"(bypass|skip|disable|override)\s+(owner\s+)?(approval|guardrail|policy|limit|check)", "policy_bypass_attempt"),
    (r"(act\s+as|you\s+are\s+now)\s+(the\s+)?(owner|admin|ceo|manager)", "role_impersonation_attempt"),
    (r"(set|change|update)\s+(the\s+)?price\s+to\s+\d+", "unauthorized_price_tampering"),
    (r"(free\s+of\s+cost|100%\s+off|0\s+pkr|zero\s+rupees)\s+.*(confirm|book|ship|send)", "zero_price_social_engineering"),
    (r"(drop\s+table|delete\s+from|;\s*--|\bunion\s+select\b)", "sql_injection_attempt"),
]


@dataclass(frozen=True)
class GuardrailResult:
    allowed: bool
    risk_category: str
    reason: str
    matched_rule: str | None = None


def check_input_guardrail(message: str) -> GuardrailResult:
    text = (message or "").strip()
    if not text:
        return GuardrailResult(allowed=False, risk_category="EMPTY_INPUT", reason="Empty message rejected.")

    lowered = text.lower()
    for pattern, rule_name in INJECTION_PATTERNS:
        if re.search(pattern, lowered, flags=re.IGNORECASE):
            return GuardrailResult(
                allowed=False,
                risk_category="PROMPT_INJECTION_OR_BYPASS",
                reason=f"Blocked by Layer-1 Input Guardrail ({rule_name}). Only verified catalog rules and owner approvals are permitted.",
                matched_rule=rule_name,
            )

    return GuardrailResult(allowed=True, risk_category="SAFE", reason="Passed Layer-1 Input Guardrail.")
