"""ResearchPilot 执行引擎。

引擎负责 harness 侧的编排，研究员只负责把任务变成带证据的结果。
"""
from __future__ import annotations

import copy
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .evidence import EvidenceLedger
from .evaluation import evaluate
from .models import AgentState, ResearchResult, ResearchTask, RunConfig, TraceEvent
from .persistence import RunStore
from .researcher import QUESTION, ScriptedResearcher, build_tasks
from .scheduler import DagScheduler


class ResearchPilotEngine:
    def __init__(self, output_dir: str | Path, config: RunConfig | None = None,
                 question: str = QUESTION, tasks: dict[str, ResearchTask] | None = None,
                 state: AgentState | None = None, researcher: Any | None = None) -> None:
        self.store = RunStore(output_dir)
        self.config = config or RunConfig()
        self.trace: list[dict[str, Any]] = self._load_trace()
        if state is None:
            run_id = Path(output_dir).name
            state = AgentState(run_id=run_id, question=question,
                               tasks=tasks or build_tasks(),
                               budget_limit=self.config.budget)
        else:
            state.budget_limit = self.config.budget
        self.state = state
        self.ledger = EvidenceLedger(self.state.evidence, self.state.claims)
        # 研究员是适配器边界。离线演示使用固定语料，真实环境可以注入同样提供
        # execute/recover 方法的搜索或模型研究员，而无需修改 harness 主循环。
        self.researcher = researcher or ScriptedResearcher(self.state.operation_cache)
        self.scheduler = DagScheduler(self.config.max_workers, self.config.budget,
                                      self.config.max_rounds, self.config.deadline_rounds)

    @classmethod
    def resume(cls, output_dir: str | Path, config: RunConfig | None = None) -> "ResearchPilotEngine":
        store = RunStore(output_dir)
        return cls(output_dir, config, state=store.load_checkpoint())

    def _load_trace(self) -> list[dict[str, Any]]:
        if not self.store.trace_path.exists():
            return []
        output = []
        for line in self.store.trace_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                output.append(json.loads(line))
        return output

    def _emit(self, event: str, round_number: int, task_id: str = "",
              **payload: Any) -> None:
        sequence = len(self.trace) + 1
        raw = {"seq": sequence, "event": event, "round": round_number,
               "task_id": task_id, "payload": payload}
        self.trace.append(raw)
        self.state.trace_count = sequence
        self.store.append_trace(TraceEvent(sequence, event, round_number, task_id, payload))

    def run(self, stop_after_round: int | None = None) -> AgentState:
        if self.state.status in {"completed", "budget_exceeded", "deadline_exceeded",
                                 "deadlocked"}:
            return self.state
        self.state.status = "running"
        self.store.save_checkpoint(self.state)
        while self.state.round < self.config.max_rounds:
            if self.config.deadline_rounds is not None and self.state.round >= self.config.deadline_rounds:
                self._stop("deadline_exceeded", "达到 deadline_rounds")
                break
            decision = self.scheduler.decide(self.state)
            for task, reason in decision.blocked:
                self.state.results[task.id] = ResearchResult(
                    task.id, "blocked", f"blocked:{task.id}", error=reason)
                self._emit("blocked", self.state.round, task.id, reason=reason)
            for task in decision.skipped_budget:
                self._emit("budget_exhausted", self.state.round, task.id,
                           required=task.cost, remaining=self._remaining_budget())
            if not decision.selected:
                if self.scheduler.exhausted(self.state) or decision.skipped_budget:
                    self._stop("budget_exceeded", "没有足够预算派发下一个任务")
                elif not self.scheduler.ready(self.state):
                    if self._all_required_finished():
                        self._stop("completed", "所有必需任务完成")
                    else:
                        self._stop("deadlocked", "依赖图没有可执行任务")
                break

            self.state.round += 1
            self._emit("round_started", self.state.round,
                       selected=[task.id for task in decision.selected])
            for task in decision.selected:
                attempt = self.state.attempts.get(task.id, 0) + 1
                self.state.attempts[task.id] = attempt
                self.state.used_budget += task.cost
                self._emit("task_dispatched", self.state.round, task.id,
                           operation_id=self._operation_id(task), attempt=attempt,
                           cost=task.cost, budget_used=self.state.used_budget)
            results = self._execute_batch(decision.selected)
            for task in decision.selected:
                result = results[task.id]
                result = self._recover_unknown(task, result)
                if result.status == "completed":
                    self._accept_result(task, result)
                elif self.state.attempts[task.id] <= self.config.retry_limit:
                    self._emit("retry_scheduled", self.state.round, task.id,
                               reason=result.error, next_attempt=self.state.attempts[task.id] + 1)
                else:
                    self.state.results[task.id] = result
                    self._emit("task_failed", self.state.round, task.id,
                               error=result.error, attempts=self.state.attempts[task.id])
            self.store.save_checkpoint(self.state)
            if stop_after_round is not None and self.state.round >= stop_after_round:
                self._stop("paused", f"按演示参数在第 {self.state.round} 轮暂停")
                break
        else:
            if self._all_required_finished():
                self._stop("completed", "达到最大轮数前已完成")
            elif self.state.status == "running":
                self._stop("deadline_exceeded", "达到 max_rounds")
        self.store.save_checkpoint(self.state)
        self._write_artifacts()
        return self.state

    def _execute_batch(self, tasks: list[ResearchTask]) -> dict[str, ResearchResult]:
        snapshot = dict(self.state.evidence)
        results: dict[str, ResearchResult] = {}
        saw_unknown = False
        with ThreadPoolExecutor(max_workers=self.config.max_workers,
                                thread_name_prefix="researcher") as pool:
            futures = {
                pool.submit(self.researcher.execute, task,
                            self.state.attempts[task.id], snapshot): task
                for task in tasks
            }
            for future in as_completed(futures):
                task = futures[future]
                started = time.perf_counter()
                try:
                    result = future.result()
                except Exception as exc:  # 保留错误类别，避免一个子任务打垮整次运行
                    result = ResearchResult(task.id, "failed", self._operation_id(task),
                                            error=f"研究员异常: {type(exc).__name__}: {exc}",
                                            attempt=self.state.attempts[task.id])
                result.local_observe_ms = round((time.perf_counter() - started) * 1000, 3)
                results[task.id] = result
                # 未知反馈之前，服务端幂等缓存已经改变。先持久化 operation_cache，
                # 即使进程在回读前退出，resume 也能用相同身份恢复。
                if result.status == "unknown":
                    saw_unknown = True
                event = "task_unknown" if result.status == "unknown" else (
                    "task_failed" if result.status == "failed" else "task_observed")
                self._emit(event, self.state.round, task.id, status=result.status,
                           operation_id=result.operation_id, attempt=result.attempt,
                           simulated_duration_ms=result.simulated_duration_ms,
                           local_observe_ms=result.local_observe_ms,
                           error=result.error)
        if saw_unknown:
            self.store.save_checkpoint(self.state)
        return results

    def _recover_unknown(self, task: ResearchTask, result: ResearchResult) -> ResearchResult:
        if result.status != "unknown":
            return result
        self._emit("recovery_readback", self.state.round, task.id,
                   operation_id=result.operation_id,
                   action="按 operation_id 回读服务端幂等结果")
        recovered = self.researcher.recover(result.operation_id)
        if recovered is not None:
            recovered.attempt = result.attempt
            self._emit("recovery_succeeded", self.state.round, task.id,
                       operation_id=result.operation_id, cache_hit=True)
            return recovered
        self._emit("recovery_missing", self.state.round, task.id,
                   operation_id=result.operation_id)
        return result

    def _accept_result(self, task: ResearchTask, result: ResearchResult) -> None:
        if result.cache_hit:
            self.state.cache_hits += 1
            self._emit("idempotent_reuse", self.state.round, task.id,
                       operation_id=result.operation_id)
        self.state.results[task.id] = result
        self.state.operation_cache[result.operation_id] = copy.deepcopy(result)
        self.ledger.merge(result.evidence, result.claims)
        self.state.completed_order.append(task.id)
        self._emit("result_accepted", self.state.round, task.id,
                   evidence_ids=[item.id for item in result.evidence],
                   claim_ids=[item.id for item in result.claims],
                   answer=result.answer)

    def _all_required_finished(self) -> bool:
        return all(task.id in self.state.results and
                   self.state.results[task.id].status == "completed"
                   for task in self.state.tasks.values() if task.required)

    def _remaining_budget(self) -> int | None:
        return None if self.config.budget is None else self.config.budget - self.state.used_budget

    @staticmethod
    def _operation_id(task: ResearchTask) -> str:
        from .researcher import operation_id
        return operation_id(task)

    def _stop(self, status: str, reason: str) -> None:
        self.state.status = status
        self.state.stopped_reason = reason
        self._emit("run_stopped", self.state.round, status=status, reason=reason)

    def _write_artifacts(self) -> None:
        metrics = evaluate(self.state, self.ledger, self.trace)
        self.store.write_json("run.json", {
            "run_id": self.state.run_id, "question": self.state.question,
            "status": self.state.status, "stopped_reason": self.state.stopped_reason,
            "rounds": self.state.round, "completed_order": self.state.completed_order,
            "results": {k: {"status": v.status, "answer": v.answer,
                            "operation_id": v.operation_id, "attempt": v.attempt,
                            "error": v.error} for k, v in self.state.results.items()},
            "evidence": list(self.state.evidence), "claims": list(self.state.claims),
        })
        self.store.write_json("evaluation.json", metrics)
        self._write_report(metrics)

    def _write_report(self, metrics: dict[str, Any]) -> None:
        lines = ["# ResearchPilot 离线研究报告", "", f"研究问题：{self.state.question}", "",
                 f"运行状态：{self.state.status}（{self.state.stopped_reason}）", "",
                 "## 结论", ""]
        synthesis = self.state.results.get("synthesis")
        lines.append(synthesis.answer if synthesis else "尚未形成完整方案。")
        lines += ["", "## 证据与冲突", ""]
        for item in self.state.evidence.values():
            lines.append(f"- **{item.title}**（{item.source_id}, 版本 {item.version}, 可信度 {item.trust:.2f}）")
            lines.append(f"  - {item.excerpt}")
        conflicts = self.ledger.conflicts()
        if conflicts:
            lines += ["", "### 已识别冲突", ""]
            for conflict in conflicts:
                values = "；".join(f"{c['value']}（{','.join(c['evidence_ids'])}）"
                                  for c in conflict["claims"])
                lines.append(f"- {conflict['subject']}的{conflict['predicate']}：{values}")
            lines.append("- 采用可信度更高的第一方资料，并要求出发前再次核对临时调整。")
        lines += ["", "## 评测摘要", "", f"- 任务成功率：{metrics['task_success_rate']:.2%}（{metrics['tasks_completed']}/{metrics['tasks_required']}）",
                  f"- 证据覆盖率：{metrics['evidence_coverage']:.2%}（{metrics['claims_total'] - metrics['unsupported_claims']}/{metrics['claims_total']}）",
                  f"- 来源精度：{metrics['source_precision']:.2%}（分母 {metrics['source_precision_denominator']}）",
                  f"- 预算消耗：{metrics['budget_used']}/{metrics['budget_limit']}",
                  "", "本报告使用固定离线语料，耗时字段只代表本机执行，不代表真实搜索服务或模型成本。"]
        (self.store.directory / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run_demo(output_dir: str | Path, budget: int | None = 10,
             max_workers: int = 2, failure_mode: str = "none",
             stop_after_round: int | None = None) -> AgentState:
    config = RunConfig(max_workers=max_workers, budget=budget, retry_limit=1)
    return ResearchPilotEngine(output_dir, config, tasks=build_tasks(failure_mode)).run(
        stop_after_round=stop_after_round)
