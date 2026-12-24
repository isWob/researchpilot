"""ResearchPilot 命令行入口。

示例：
    python -m projects.researchpilot.cli demo
    python -m projects.researchpilot.cli demo --failure-mode unknown_after_commit
    python -m projects.researchpilot.cli benchmark
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .engine import ResearchPilotEngine, run_demo
from .models import RunConfig
from .evolution import EvolutionStore

ROOT = Path(__file__).resolve().parent


def _summary(output: Path, state) -> dict[str, object]:
    return {"output": str(output), "status": state.status,
            "stopped_reason": state.stopped_reason, "rounds": state.round,
            "completed_order": state.completed_order, "budget_used": state.used_budget,
            "cache_hits": state.cache_hits,
            "artifacts": ["run.json", "trace.jsonl", "evaluation.json",
                           "checkpoint.json", "report.md"]}


def _new_dir(base: Path) -> Path:
    if not base.exists():
        return base
    index = 2
    while True:
        candidate = base.with_name(f"{base.name}-{index}")
        if not candidate.exists():
            return candidate
        index += 1


def command_demo(args: argparse.Namespace) -> None:
    output = _new_dir(Path(args.output)) if args.new else Path(args.output)
    state = run_demo(output, budget=args.budget, max_workers=args.workers,
                     failure_mode=args.failure_mode,
                     stop_after_round=args.stop_after_round)
    print(json.dumps(_summary(output, state), ensure_ascii=False, indent=2))


def command_resume(args: argparse.Namespace) -> None:
    output = Path(args.output)
    config = RunConfig(max_workers=args.workers, budget=args.budget,
                       max_rounds=args.max_rounds, retry_limit=1)
    engine = ResearchPilotEngine.resume(output, config)
    state = engine.run()
    print(json.dumps(_summary(output, state), ensure_ascii=False, indent=2))


def command_benchmark(args: argparse.Namespace) -> None:
    root = Path(args.output)
    root.mkdir(parents=True, exist_ok=True)
    scenarios = [
        ("normal", 10, "none"),
        ("unknown-result-recovery", 10, "unknown_after_commit"),
        ("budget-three", 3, "none"),
    ]
    rows = []
    for name, budget, failure_mode in scenarios:
        output = _new_dir(root / name) if args.new else root / name
        state = run_demo(output, budget=budget, max_workers=2,
                         failure_mode=failure_mode)
        evaluation = json.loads((output / "evaluation.json").read_text(encoding="utf-8"))
        rows.append({"scenario": name, "output": str(output),
                     "status": state.status, "task_success_rate": evaluation["task_success_rate"],
                     "evidence_coverage": evaluation["evidence_coverage"],
                     "budget_used": evaluation["budget_used"],
                     "cache_hits": evaluation["cache_hits"],
                     "failure_categories": evaluation["failure_categories"]})
    (root / "benchmark.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps(rows, ensure_ascii=False, indent=2))


def _load_env(path: Path | None) -> None:
    if path is None or not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key.replace("_", "").isalnum():
            os.environ.setdefault(key, value)


def command_live(args: argparse.Namespace) -> None:
    _load_env(args.env_file)
    from urllib.parse import urlparse

    from .live_agents import LiveResearchTeam
    from .provider import ChatClient, TavilySearch

    try:
        client = ChatClient.from_env()
        search = TavilySearch.from_env()
    except ValueError as exc:
        raise SystemExit(f"Live 配置错误：{exc}。请先填写项目 .env。") from None
    host = urlparse(os.getenv("RESEARCHPILOT_BASE_URL", "")).hostname
    if host not in {"localhost", "127.0.0.1", "::1"} and not args.allow_remote_data_upload:
        raise SystemExit("远端模型将收到研究问题和网页片段。确认数据可发送后再加 --allow-remote-data-upload")
    output = _new_dir(Path(args.output)) if args.new else Path(args.output)
    team = LiveResearchTeam(client, search, output, max_workers=args.workers,
                            max_model_calls=args.max_model_calls,
                            max_searches=args.max_searches,
                            max_context_chars=args.max_context_chars)
    result = team.run(args.question)
    print(json.dumps({"run_id": result["run_id"], "status": result["status"],
                      "output": str(output), "agents": result["agents"],
                      "evidence_count": len(result["evidence"]),
                      "model_calls": result["model_calls"],
                      "search_calls": result["search_calls"],
                      "error": result["error"]}, ensure_ascii=False, indent=2))
    if result["status"] != "completed":
        raise SystemExit("研究运行未正常完成，请查看 run.json 和 trace.jsonl")


def command_team_demo(args: argparse.Namespace) -> None:
    from .demo_team import run_demo as run_team_demo

    output = _new_dir(Path(args.output)) if args.new else Path(args.output)
    result = run_team_demo(output)
    print(json.dumps({"run_id": result["run_id"], "status": result["status"],
                      "output": str(output), "roles": sorted({item["role"] for item in result["agents"]}
                                                               | {"supervisor", "fact_checker", "writer"}),
                      "researchers": len(result["agents"]),
                      "evidence_count": len(result["evidence"]),
                      "model_calls": result["model_calls"],
                      "search_calls": result["search_calls"],
                      "metrics": result["metrics"]}, ensure_ascii=False, indent=2))


def _evolution_store(args: argparse.Namespace) -> EvolutionStore:
    return EvolutionStore(args.db or "projects/researchpilot/artifacts/evolution.sqlite")


def command_evolve_ingest(args: argparse.Namespace) -> None:
    result = _evolution_store(args).ingest_run(args.run, policy_version=args.policy_version)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def command_evolve_list(args: argparse.Namespace) -> None:
    print(json.dumps(_evolution_store(args).list_examples(args.status, args.limit),
                     ensure_ascii=False, indent=2))


def command_evolve_review(args: argparse.Namespace) -> None:
    _evolution_store(args).review(args.example_id, args.decision,
                                  reviewer=args.reviewer, note=args.note)
    print(json.dumps({"id": args.example_id, "decision": args.decision,
                      "reviewer": args.reviewer}, ensure_ascii=False, indent=2))


def command_evolve_export(args: argparse.Namespace) -> None:
    count = _evolution_store(args).export(args.output, kind=args.kind,
                                          approved_only=not args.include_pending)
    print(json.dumps({"output": args.output, "kind": args.kind, "examples": count},
                     ensure_ascii=False, indent=2))


def command_evolve_pair(args: argparse.Namespace) -> None:
    pair_id = _evolution_store(args).add_preference_pair(
        args.chosen, args.rejected, reviewer=args.reviewer, rationale=args.rationale)
    print(json.dumps({"pair_id": pair_id, "status": "pending_review"},
                     ensure_ascii=False, indent=2))


def command_evolve_pair_review(args: argparse.Namespace) -> None:
    _evolution_store(args).review_pair(args.pair_id, args.decision)
    print(json.dumps({"pair_id": args.pair_id, "decision": args.decision},
                     ensure_ascii=False, indent=2))


def command_evolve_experiment(args: argparse.Namespace) -> None:
    metrics = json.loads(Path(args.metrics).read_text(encoding="utf-8"))
    experiment_id = _evolution_store(args).record_experiment(
        args.name, args.policy_version, args.dataset_version, metrics, args.status)
    print(json.dumps({"experiment_id": experiment_id, "status": args.status},
                     ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ResearchPilot 研究 Agent 与 Harness")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="运行一次确定性的研究任务 DAG")
    demo.add_argument("--output", default="projects/researchpilot/artifacts/demo")
    demo.add_argument("--budget", type=int, default=10)
    demo.add_argument("--workers", type=int, default=2)
    demo.add_argument("--failure-mode", choices=["none", "unknown_after_commit",
                                                  "transient", "permanent"], default="none")
    demo.add_argument("--stop-after-round", type=int)
    demo.add_argument("--new", action="store_true", help="若目录已存在则创建带序号的新目录")
    demo.set_defaults(func=command_demo)
    resume = sub.add_parser("resume", help="从 checkpoint 恢复一次暂停的运行")
    resume.add_argument("--output", required=True)
    resume.add_argument("--budget", type=int, default=10)
    resume.add_argument("--workers", type=int, default=2)
    resume.add_argument("--max-rounds", type=int, default=10)
    resume.set_defaults(func=command_resume)
    benchmark = sub.add_parser("benchmark", help="运行正常、恢复和预算受限三组对照")
    benchmark.add_argument("--output", default="projects/researchpilot/artifacts/benchmark")
    benchmark.add_argument("--new", action="store_true")
    benchmark.set_defaults(func=command_benchmark)
    live = sub.add_parser("live", help="运行 LLM Supervisor + 并行 Researcher + 核验员 + Writer")
    live.add_argument("--question", required=True, help="需要研究的问题，最多 6000 字符")
    live.add_argument("--output", default="projects/researchpilot/artifacts/live")
    live.add_argument("--env-file", type=Path, default=ROOT / ".env")
    live.add_argument("--workers", type=int, default=3)
    live.add_argument("--max-model-calls", type=int, default=24)
    live.add_argument("--max-searches", type=int, default=12)
    live.add_argument("--max-context-chars", type=int, default=120_000)
    live.add_argument("--allow-remote-data-upload", action="store_true",
                      help="确认允许将研究问题和网页片段发往远程模型后启用")
    live.add_argument("--new", action="store_true")
    live.set_defaults(func=command_live)
    team_demo = sub.add_parser("team-demo", help="离线演示多 Agent 角色链，不调用外部服务")
    team_demo.add_argument("--output", default="projects/researchpilot/artifacts/multiagent-demo")
    team_demo.add_argument("--new", action="store_true")
    team_demo.set_defaults(func=command_team_demo)
    evolve = sub.add_parser("evolve", help="采集、审核和导出 Agent 自进化数据")
    evolve_sub = evolve.add_subparsers(dest="evolve_command", required=True)
    ingest = evolve_sub.add_parser("ingest", help="从一次运行产物创建待审核轨迹样本")
    ingest.add_argument("--run", required=True, help="包含 run.json、trace.jsonl 的运行目录")
    ingest.add_argument("--policy-version", default="live-v1")
    ingest.add_argument("--db")
    ingest.set_defaults(func=command_evolve_ingest)
    listing = evolve_sub.add_parser("list", help="查看轨迹样本审核状态")
    listing.add_argument("--status", choices=["", "pending_review", "approved", "rejected"], default="")
    listing.add_argument("--limit", type=int, default=100)
    listing.add_argument("--db")
    listing.set_defaults(func=command_evolve_list)
    review = evolve_sub.add_parser("review", help="人工批准或拒绝轨迹样本")
    review.add_argument("--example-id", required=True)
    review.add_argument("--decision", choices=["approve", "reject"], required=True)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--note", default="")
    review.add_argument("--db")
    review.set_defaults(func=command_evolve_review)
    export = evolve_sub.add_parser("export", help="导出审核后的 SFT 或评测 JSONL")
    export.add_argument("--output", required=True)
    export.add_argument("--kind", choices=["sft", "evaluation", "dpo"], default="sft")
    export.add_argument("--include-pending", action="store_true",
                        help="包含未审核样本，生产训练数据不建议使用")
    export.add_argument("--db")
    export.set_defaults(func=command_evolve_export)
    pair = evolve_sub.add_parser("pair", help="登记一个人工策划的偏好比较对")
    pair.add_argument("--chosen", required=True)
    pair.add_argument("--rejected", required=True)
    pair.add_argument("--reviewer", required=True)
    pair.add_argument("--rationale", required=True)
    pair.add_argument("--db")
    pair.set_defaults(func=command_evolve_pair)
    pair_review = evolve_sub.add_parser("review-pair", help="批准或拒绝偏好比较对")
    pair_review.add_argument("--pair-id", required=True)
    pair_review.add_argument("--decision", choices=["approve", "reject"], required=True)
    pair_review.add_argument("--db")
    pair_review.set_defaults(func=command_evolve_pair_review)
    experiment = evolve_sub.add_parser("experiment", help="记录一个评测实验版本与结果")
    experiment.add_argument("--name", required=True)
    experiment.add_argument("--policy-version", required=True)
    experiment.add_argument("--dataset-version", required=True)
    experiment.add_argument("--metrics", required=True, help="包含评测指标的 JSON 文件")
    experiment.add_argument("--status", choices=["candidate", "promoted", "rejected"],
                            default="candidate")
    experiment.add_argument("--db")
    experiment.set_defaults(func=command_evolve_experiment)
    return parser


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
