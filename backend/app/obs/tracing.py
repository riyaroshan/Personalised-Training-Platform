from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from app.obs.cost import estimate_cost

_persist: ContextVar[bool] = ContextVar("obs_persist", default=True)


@contextmanager
def silence_tracing():
    token = _persist.set(False)
    try:
        yield
    finally:
        _persist.reset(token)


class TraceRecorder:
    def __init__(
        self,
        kind: str,
        *,
        user_id: str | None = None,
        prompt_version: str | None = None,
        request_text: str | None = None,
        model: str | None = None,
    ):
        self.id = str(uuid.uuid4())
        self.kind = kind
        self.user_id = user_id
        self.prompt_version = prompt_version
        self.request_text = (request_text or "")[:500]
        self.model = model
        self.started = time.perf_counter()
        self.spans: list[dict[str, Any]] = []
        self.input_tokens = 0
        self.output_tokens = 0
        self.source: str | None = None
        self.status = "ok"
        self.response_preview: str | None = None
        self.retrieved_documents: list[str] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.evaluation: dict[str, Any] = {}
        self.fallback_reason: str | None = None

    @contextmanager
    def span(self, name: str, **meta: Any):
        started = time.perf_counter()
        error: str | None = None
        try:
            yield
        except Exception as exc:
            error = str(exc)
            raise
        finally:
            self.spans.append(
                {
                    "name": name,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    "error": error,
                    "meta": {key: value for key, value in meta.items() if value is not None},
                }
            )

    def finish(self) -> str:
        latency_ms = round((time.perf_counter() - self.started) * 1000, 2)
        cost = estimate_cost(self.input_tokens, self.output_tokens)
        if not _persist.get():
            return self.id
        try:
            from app.db import SessionLocal
            from app.models import AiTrace

            row = AiTrace(
                id=self.id,
                user_id=self.user_id,
                kind=self.kind,
                prompt_version=self.prompt_version,
                model=self.model,
                source=self.source,
                status=self.status,
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                request_text=self.request_text,
                response_preview=(self.response_preview or "")[:500],
                retrieved_documents=self.retrieved_documents,
                tool_calls=self.tool_calls,
                evaluation=self.evaluation,
                fallback_reason=self.fallback_reason,
                spans=self.spans,
                created_at=datetime.now(UTC),
            )
            db = SessionLocal()
            try:
                db.add(row)
                db.commit()
            finally:
                db.close()
        except Exception:
            return self.id
        return self.id


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int(round((pct / 100) * (len(ordered) - 1)))
    return round(ordered[index], 2)


def dashboard(db, *, limit: int = 200) -> dict[str, Any]:
    from app.models import AiTrace

    rows = db.query(AiTrace).order_by(AiTrace.created_at.desc()).limit(limit).all()
    latencies = [row.latency_ms for row in rows]
    tool_failures = 0
    retrieval_hits = 0
    rag_count = 0
    grounded = 0
    scored = 0
    for row in rows:
        for span in row.spans or []:
            if span.get("error") or (span.get("name", "").startswith("tool.") and span.get("meta", {}).get("ok") is False):
                tool_failures += 1
        used_knowledge = row.kind == "rag" or any(
            (call or {}).get("name") == "search_knowledge" for call in (row.tool_calls or [])
        )
        if used_knowledge:
            rag_count += 1
            if row.retrieved_documents:
                retrieval_hits += 1
        if "grounded" in (row.evaluation or {}):
            scored += 1
            grounded += int(bool(row.evaluation.get("grounded")))
        elif "cited" in (row.evaluation or {}):
            scored += 1
            grounded += int(bool(row.evaluation.get("cited")))
    return {
        "traces": len(rows),
        "p50_latency_ms": percentile(latencies, 50),
        "p95_latency_ms": percentile(latencies, 95),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "cost_total_usd": round(sum(row.cost_usd for row in rows), 8),
        "cost_per_request": round(sum(row.cost_usd for row in rows) / len(rows), 8) if rows else 0.0,
        "avg_input_tokens": round(sum(row.input_tokens for row in rows) / len(rows), 2) if rows else 0.0,
        "avg_output_tokens": round(sum(row.output_tokens for row in rows) / len(rows), 2) if rows else 0.0,
        "tool_call_failures": tool_failures,
        "retrieval_hit_rate": round(retrieval_hits / rag_count, 4) if rag_count else 0.0,
        "evaluation_score": round(grounded / scored, 4) if scored else 0.0,
        "by_kind": _by_kind(rows),
    }


def _by_kind(rows) -> dict[str, dict[str, float]]:
    groups: dict[str, list] = {}
    for row in rows:
        groups.setdefault(row.kind, []).append(row)
    return {
        kind: {
            "count": float(len(items)),
            "p50_latency_ms": percentile([item.latency_ms for item in items], 50),
            "cost_usd": round(sum(item.cost_usd for item in items), 8),
        }
        for kind, items in groups.items()
    }


def trace_public(row) -> dict[str, Any]:
    return {
        "trace_id": row.id,
        "user_id": row.user_id,
        "kind": row.kind,
        "prompt_version": row.prompt_version,
        "model": row.model,
        "source": row.source,
        "status": row.status,
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "cost_usd": row.cost_usd,
        "latency_ms": row.latency_ms,
        "request_text": row.request_text,
        "response_preview": row.response_preview,
        "retrieved_documents": row.retrieved_documents,
        "tool_calls": row.tool_calls,
        "evaluation": row.evaluation,
        "fallback_reason": row.fallback_reason,
        "spans": row.spans,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
