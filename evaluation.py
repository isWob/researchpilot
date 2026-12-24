"""离线评测。所有指标都标注分母，避免把派发数量冒充模型质量。"""
from __future__ import annotations

from collections import Counter
from typing import Any

from .evidence import EvidenceLedger
from .models import AgentState


def evaluate(state: AgentState, ledger: EvidenceLedger,
             trace: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    trace = trace or []
    required = [task for task in state.tasks.values() if task.required]
    completed = [task for task in required
                 if state.results.get(task.id, None)
                 and state.results[task.id].status == "completed"]
    expected_sources = set(source for task in required for source in task.expected_sources)
    observed_sources = {item.source_id for item in state.evidence.values()}
    source_precision_denominator = len(observed_sources)
    source_precision = (len(observed_sources & expected_sources) / source_precision_denominator
                        if source_precision_denominator else 1.0)
    conflicts = ledger.conflicts()
    failure_categories = Counter()
    for event in trace:
        if event.get("event") in {"task_failed", "task_unknown", "blocked", "budget_exhausted"}:
            failure_categories[event["event"]] += 1
    coverage = ledger.coverage()
    return {
        "metric_definitions": {
            "task_success_rate": "required tasks completed / required tasks",
            "evidence_coverage": "claims with at least one evidence id / all claims",
            "source_precision": "expected source IDs observed / observed source IDs",
            "conflict_count": "distinct subject/predicate groups with >1 value",
            "budget_utilization": "used budget / configured budget",
        },
        "task_success_rate": round(len(completed) / len(required), 4) if required else 1.0,
        "tasks_completed": len(completed), "tasks_required": len(required),
        "evidence_coverage": coverage["evidence_coverage"],
        "claims_total": coverage["claims_total"],
        "unsupported_claims": coverage["unsupported_claims"],
        "source_precision": round(source_precision, 4),
        "source_precision_denominator": source_precision_denominator,
        "expected_sources": sorted(expected_sources),
        "observed_sources": sorted(observed_sources),
        "conflict_count": len(conflicts), "conflicts": conflicts,
        "dispatch_count": sum(1 for event in trace if event.get("event") == "task_dispatched"),
        "cache_hits": state.cache_hits,
        "budget_used": state.used_budget, "budget_limit": state_used_limit(state),
        "budget_utilization": budget_utilization(state),
        "failure_categories": dict(failure_categories),
        "status": state.status, "stopped_reason": state.stopped_reason,
    }


def state_used_limit(state: AgentState) -> int | None:
    # Engine writes the limit as a synthetic attribute for reporting.
    return getattr(state, "budget_limit", None)


def budget_utilization(state: AgentState) -> float | None:
    limit = state_used_limit(state)
    if limit in (None, 0):
        return None if limit is None else 1.0
    return round(state.used_budget / limit, 4)
