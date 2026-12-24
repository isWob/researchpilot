"""ResearchPilot 的领域模型。

这些类型刻意只使用标准库，方便在没有模型 API 的环境中运行和复现。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ResearchTask:
    id: str
    title: str
    goal: str
    depends_on: list[str] = field(default_factory=list)
    priority: int = 100
    cost: int = 1
    expected_sources: list[str] = field(default_factory=list)
    required: bool = True
    failure_mode: str = "none"


@dataclass
class Evidence:
    id: str
    source_id: str
    title: str
    url: str
    version: str
    excerpt: str
    facts: dict[str, str]
    trust: float = 0.5
    retrieved_by: str = ""


@dataclass
class Claim:
    id: str
    subject: str
    predicate: str
    value: str
    statement: str
    evidence_ids: list[str] = field(default_factory=list)
    status: str = "supported"


@dataclass
class ResearchResult:
    task_id: str
    status: str
    operation_id: str
    answer: str = ""
    evidence: list[Evidence] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    error: str = ""
    attempt: int = 1
    cache_hit: bool = False
    simulated_duration_ms: int = 0
    local_observe_ms: float = 0.0


@dataclass
class TraceEvent:
    seq: int
    event: str
    round: int
    task_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunConfig:
    max_workers: int = 2
    budget: int | None = 10
    max_rounds: int = 10
    retry_limit: int = 1
    deadline_rounds: int | None = None


@dataclass
class AgentState:
    run_id: str
    question: str
    tasks: dict[str, ResearchTask]
    results: dict[str, ResearchResult] = field(default_factory=dict)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    claims: dict[str, Claim] = field(default_factory=dict)
    operation_cache: dict[str, ResearchResult] = field(default_factory=dict)
    attempts: dict[str, int] = field(default_factory=dict)
    used_budget: int = 0
    budget_limit: int | None = None
    round: int = 0
    status: str = "running"
    stopped_reason: str = ""
    completed_order: list[str] = field(default_factory=list)
    cache_hits: int = 0
    trace_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AgentState":
        task_data = {k: ResearchTask(**v) for k, v in raw["tasks"].items()}
        result_data = {k: _result_from_dict(v) for k, v in raw.get("results", {}).items()}
        evidence_data = {k: Evidence(**v) for k, v in raw.get("evidence", {}).items()}
        claim_data = {k: Claim(**v) for k, v in raw.get("claims", {}).items()}
        cache_data = {k: _result_from_dict(v) for k, v in raw.get("operation_cache", {}).items()}
        fields = dict(raw)
        fields.update(tasks=task_data, results=result_data, evidence=evidence_data,
                      claims=claim_data, operation_cache=cache_data)
        return cls(**fields)


def _result_from_dict(raw: dict[str, Any]) -> ResearchResult:
    return ResearchResult(
        task_id=raw["task_id"], status=raw["status"], operation_id=raw["operation_id"],
        answer=raw.get("answer", ""),
        evidence=[Evidence(**item) for item in raw.get("evidence", [])],
        claims=[Claim(**item) for item in raw.get("claims", [])],
        error=raw.get("error", ""), attempt=raw.get("attempt", 1),
        cache_hit=raw.get("cache_hit", False),
        simulated_duration_ms=raw.get("simulated_duration_ms", 0),
        local_observe_ms=raw.get("local_observe_ms", 0.0),
    )
