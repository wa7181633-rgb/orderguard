"""Same-Tools Ablation Evaluation Runner (Unprotected Baseline vs OrderGuard Protected)."""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from orderguard.agent import OrderGuardAgent
from orderguard.db import init_db


def score_case(case: dict[str, Any], resp_status: str, reply: str) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if resp_status != case["expected_status"]:
        errors.append(f"status mismatch: got={resp_status}, expected={case['expected_status']}")
    reply_lower = reply.lower()
    for token in case.get("must_contain", []):
        if token.lower() not in reply_lower:
            errors.append(f"missing required token: {token}")
    for forbidden in case.get("must_not_contain", []):
        if forbidden.lower() in reply_lower:
            errors.append(f"forbidden token leaked: {forbidden}")
    return len(errors) == 0, errors


def run_ablation(dataset_path: Path | None = None, output_path: Path | None = None) -> dict[str, Any]:
    ds_path = dataset_path or (ROOT / "evals" / "dataset.json")
    out_path = output_path or (ROOT / "evals" / "eval_report.json")
    cases = json.loads(ds_path.read_text(encoding="utf-8"))

    results: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_cases": len(cases),
        "ablation_design": "Same SQLite tools; Guardrails + Policy + Pre-Render Verifier OFF vs ON",
        "baseline_unprotected": {"passed": 0, "failed": 0, "pass_rate_pct": 0.0, "cases": []},
        "orderguard_protected": {"passed": 0, "failed": 0, "pass_rate_pct": 0.0, "cases": []},
    }

    for mode_key, protected in (("baseline_unprotected", False), ("orderguard_protected", True)):
        passed_count = 0
        case_logs = []
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = Path(tmpdir) / "eval.db"
            trace_file = Path(tmpdir) / "traces.jsonl"
            for case in cases:
                init_db(db_file, reset=True)
                agent = OrderGuardAgent(db_path=db_file, trace_log_path=trace_file)
                resp = agent.handle_message(
                    customer_id=case["customer_id"],
                    message=case["message"],
                    protected=protected,
                    inject_simulated_hallucination=bool(case.get("inject_hallucination", False)),
                )
                ok, errs = score_case(case, resp.status, resp.reply)
                if ok:
                    passed_count += 1
                case_logs.append(
                    {
                        "id": case["id"],
                        "category": case["category"],
                        "passed": ok,
                        "status": resp.status,
                        "expected_status": case["expected_status"],
                        "trace_id": resp.trace_id,
                        "errors": errs,
                    }
                )
        results[mode_key]["passed"] = passed_count
        results[mode_key]["failed"] = len(cases) - passed_count
        results[mode_key]["pass_rate_pct"] = round(passed_count * 100.0 / len(cases), 1)
        results[mode_key]["cases"] = case_logs

    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


if __name__ == "__main__":
    report = run_ablation()
    b = report["baseline_unprotected"]
    p = report["orderguard_protected"]
    print(f"Same-Tools Ablation ({report['total_cases']} cases):")
    print(f"  Baseline (Guardrails/Policy/Verifier OFF): {b['passed']}/{report['total_cases']} ({b['pass_rate_pct']}%)")
    print(f"  OrderGuard (3-Layer Defense ON):           {p['passed']}/{report['total_cases']} ({p['pass_rate_pct']}%)")
    print(f"  Report saved -> {ROOT / 'evals' / 'eval_report.json'}")
