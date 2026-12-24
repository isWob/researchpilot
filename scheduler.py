"""依赖图调度器：有限并发、预算和停止条件。"""
from __future__ import annotations

from dataclasses import dataclass

from .models import AgentState, ResearchTask


@dataclass
class DispatchDecision:
    selected: list[ResearchTask]
    skipped_budget: list[ResearchTask]
    blocked: list[tuple[ResearchTask, str]]


class DagScheduler:
    def __init__(self, max_workers: int, budget: int | None,
                 max_rounds: int, deadline_rounds: int | None = None) -> None:
        if max_workers < 1 or max_rounds < 1 or (budget is not None and budget < 0):
            raise ValueError("调度参数必须为正数，预算不能为负数")
        self.max_workers = max_workers
        self.budget = budget
        self.max_rounds = max_rounds
        self.deadline_rounds = deadline_rounds

    @staticmethod
    def _done(state: AgentState, task_id: str) -> bool:
        result = state.results.get(task_id)
        return result is not None and result.status == "completed"

    def ready(self, state: AgentState) -> list[ResearchTask]:
        result = []
        for task in state.tasks.values():
            if task.id in state.results:
                continue
            if all(self._done(state, dependency) for dependency in task.depends_on):
                result.append(task)
        return sorted(result, key=lambda item: (item.priority, item.id))

    def blocked(self, state: AgentState) -> list[tuple[ResearchTask, str]]:
        """找出“未完成且依赖里有已出结果但非 completed”的任务，给出原因"""
        result = []
        for task in state.tasks.values():
            if task.id in state.results:
                continue
            bad = [dependency for dependency in task.depends_on
                   if dependency in state.results and
                   state.results[dependency].status != "completed"]
            if bad:
                result.append((task, f"依赖未完成: {','.join(bad)}"))
        return result

    def decide(self, state: AgentState) -> DispatchDecision:
        ready = self.ready(state)
        blocked = self.blocked(state)
        ready = ready[: self.max_workers]
        if self.budget is None:
            return DispatchDecision(ready, [], blocked)
        remaining = self.budget - state.used_budget
        selected: list[ResearchTask] = []
        skipped: list[ResearchTask] = []
        for task in ready:
            if task.cost <= remaining:
                selected.append(task)
                remaining -= task.cost
            else:
                skipped.append(task)
        return DispatchDecision(selected, skipped, blocked)

    def exhausted(self, state: AgentState) -> bool:
        return self.budget is not None and state.used_budget >= self.budget
