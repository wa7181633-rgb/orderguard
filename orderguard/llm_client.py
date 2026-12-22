"""Zero-dependency free-tier LLM adapter (Groq / Gemini / OpenRouter) with deterministic local fallback."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

PROVIDER_DEFAULTS = {
    "groq": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "model": "llama-3.3-70b-versatile",
    },
    "openrouter": {
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
    },
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "model": "gemini-2.0-flash",
    },
}


def polish_reply_with_free_llm(
    customer_message: str,
    verified_draft: str,
    ledger_facts: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """
    Optionally refines the customer-facing WhatsApp reply using a free-tier LLM (non-streaming).
    The output is STILL passed through Layer-3 Pre-Render Verifier before rendering.
    Falls back cleanly to verified_draft when LLM_API_KEY is unset or unreachable.
    """
    provider = os.getenv("LLM_PROVIDER", "local").strip().lower()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if provider == "local" or not api_key or provider not in PROVIDER_DEFAULTS:
        return verified_draft, {"provider": "local_deterministic", "live_llm_used": False}

    cfg = PROVIDER_DEFAULTS[provider]
    model = os.getenv("LLM_MODEL", cfg["model"]).strip() or cfg["model"]
    url = os.getenv("LLM_BASE_URL", cfg["url"]).strip() or cfg["url"]

    system_prompt = (
        "You are OrderGuard, a polite Pakistani apparel/textile WhatsApp shop assistant. "
        "Rewrite the verified response concisely for the customer. "
        "STRICT RULES: Never change, round, or invent any SKU, stock count, order ID, ticket ID, or PKR amount. "
        "Keep every exact SKU and PKR amount verbatim from the verified draft."
    )
    payload = {
        "model": model,
        "temperature": 0.1,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    f"Customer message: {customer_message}\n"
                    f"Verified draft (ground truth): {verified_draft}\n"
                    f"Verified ledger facts JSON: {json.dumps(ledger_facts, default=str)[:1200]}"
                ),
            },
        ],
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "OrderGuard/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            content = body["choices"][0]["message"]["content"].strip()
            if content:
                return content, {"provider": provider, "model": model, "live_llm_used": True}
    except (urllib.error.URLError, KeyError, IndexError, TimeoutError, ValueError) as exc:
        return verified_draft, {"provider": provider, "live_llm_used": False, "fallback_reason": str(exc)}

    return verified_draft, {"provider": provider, "live_llm_used": False}
