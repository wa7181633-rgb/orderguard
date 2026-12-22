# OrderGuard — Zero-Hallucination SMB WhatsApp & Wholesale Operations Agent

**Track:** Track 1 — Real Business Problems (Future AGI Hacks)  
**Stack:** Python 3.11, FastAPI, SQLite Operational Ledger, Future AGI TraceAI (`fi-instrumentation-otel`, `batch=False`), Free-Tier LLM Adapter (Groq / Gemini / OpenRouter / Local Fallback), 20-Case Same-Tools Ablation Harness

## The Real Business Problem
Small and mid-size textile/apparel WhatsApp shops lose revenue daily to slow replies, manual stock miscounts, unauthorized discount promises, and missed invoice follow-ups. One hallucinated price or out-of-stock promise destroys customer trust and margin.

## How OrderGuard Avoids Hallucinating
OrderGuard never lets an LLM invent prices, stock quantities, or order approvals. Every SKU, price, stock level, and customer credit limit is queried from a live SQLite operational ledger, and every customer message passes through a **3-layer fail-closed defense**: (1) a Layer-1 Input Guardrail blocking prompt injection, role impersonation, and price tampering; (2) a Layer-2 Deterministic Policy Engine that auto-confirms safe standard orders while escalating discounts, refunds, out-of-stock requests, high-value orders (>= PKR 50,000), and credit-limit breaches to a live Owner Approval queue; and (3) a Layer-3 Pre-Render Numeric & SKU Verifier (with token streaming disabled) that canonicalizes currency and blocks any draft citing an unverified SKU or PKR amount before it reaches the customer.

## 20-Case Same-Tools Ablation Results (Verified)
- **Baseline (Same SQLite tools, 3-Layer Defense OFF):** `5/20` (`25.0%`)
- **OrderGuard (3-Layer Defense ON):** `20/20` (`100.0%`)

## Cloud-First Run (Zero Desktop PC Needed)
- **1-Click Free Cloud Hosting:** Deploy directly from this repo on **Render.com** (`render.yaml` included) or **Hugging Face Spaces** (`Dockerfile` included, port `7860`), or run in **GitHub Codespaces** right in your browser.
- **Quick Start:**

```bash
pip install -r requirements.txt
pytest -v
python evals/run_evals.py
uvicorn orderguard.app:app --reload --port 8000
```
