"""Observability & Future AGI TraceAI OpenTelemetry bridge with immediate flush + local JSONL trace store."""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_TRACE_LOG = Path(__file__).resolve().parent.parent / "data" / "traces.jsonl"


@dataclass
class SpanRecord:
    span_id: str
    trace_id: str
    name: str
    status: str
    latency_ms: float
    attributes: dict[str, Any] = field(default_factory=dict)


class TraceSession:
    """Tracks structured spans per agent turn and flushes immediately to JSONL + optional Future AGI TraceAI OTel."""

    def __init__(self, trace_log_path: Path | str = DEFAULT_TRACE_LOG) -> None:
        self.trace_id = f"tr_{uuid.uuid4().hex[:12]}"
        self.trace_log_path = Path(trace_log_path)
        self.spans: list[SpanRecord] = []
        self._fi_enabled = bool(os.getenv("FI_API_KEY") and os.getenv("FI_SECRET_KEY"))

    def record_span(self, name: str, status: str, start_ts: float, attributes: dict[str, Any]) -> SpanRecord:
        latency_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
        span = SpanRecord(
            span_id=f"sp_{uuid.uuid4().hex[:8]}",
            trace_id=self.trace_id,
            name=name,
            status=status,
            latency_ms=latency_ms,
            attributes=attributes,
        )
        self.spans.append(span)
        return span

    def flush(self) -> dict[str, Any]:
        """Immediate synchronous flush (batch=False semantics) so live dashboards never wait on shutdown."""
        self.trace_log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "trace_id": self.trace_id,
            "future_agi_cloud_configured": self._fi_enabled,
            "spans": [asdict(s) for s in self.spans],
        }
        with self.trace_log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        return record


def try_register_future_agi_otel() -> dict[str, Any]:
    """
    Registers Future AGI TraceAI OpenTelemetry provider with batch=False (immediate flush)
    when FI_API_KEY, FI_SECRET_KEY, and fi-instrumentation-otel are present.
    """
    api_key = os.getenv("FI_API_KEY")
    secret_key = os.getenv("FI_SECRET_KEY")
    if not (api_key and secret_key):
        return {"enabled": False, "reason": "FI_API_KEY / FI_SECRET_KEY not set (using local OTel JSONL trace store)."}

    try:
        from fi_instrumentation import register  # type: ignore

        provider = register(
            project_name=os.getenv("FI_PROJECT_NAME", "orderguard-future-agi-hacks"),
            batch=False,
        )
        return {"enabled": True, "provider": str(type(provider).__name__), "batch": False}
    except Exception as exc:  # pragma: no cover - optional cloud SDK
        return {"enabled": False, "reason": f"fi-instrumentation-otel unavailable: {exc}"}
