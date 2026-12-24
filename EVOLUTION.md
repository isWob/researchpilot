# ResearchPilot 企业级 Agent 自进化闭环

ResearchPilot 更适合先实现研究质量自进化，因为它已经有结构化 Claim、evidence、核验结果和研究指标。当前闭环由 `evolution.py` 管理：

```text
运行产物 → 轨迹采集 → 程序失败分类 → 人工审核 → 数据集导出 → 固定评测 → 实验记录 → 灰度发布
```

## 采集与审核

```powershell
python -m projects.researchpilot.cli evolve ingest \
  --run projects/researchpilot/artifacts/multiagent-optimized \
  --policy-version live-v1
python -m projects.researchpilot.cli evolve list --status pending_review
python -m projects.researchpilot.cli evolve review \
  --example-id <id> --decision approve --reviewer <name> \
  --note "引用完整，研究流程可复用"
```

系统会把样本归类为 `execution_failure`、`budget_exhausted`、`researcher_failure`、
`claim_support_low`、`citation_error`、`dependency_blocked` 或 `completed`。分类是筛选线索，
不是人工金标准。

## 数据导出

```powershell
python -m projects.researchpilot.cli evolve export \
  --kind sft --output artifacts/evolution/sft.jsonl
python -m projects.researchpilot.cli evolve export \
  --kind evaluation --output artifacts/evolution/eval.jsonl
```

只有已批准且分类为 `completed` 的轨迹进入默认 SFT 导出。评测导出带有
`requires_gold_review`，需要人工提供参考答案或评分标准。

偏好数据必须先人工挑选同一问题的一好一坏两个已批准样本：

```powershell
python -m projects.researchpilot.cli evolve pair \
  --chosen <good-id> --rejected <bad-id> --reviewer <name> \
  --rationale "好样本引用了已核验来源，坏样本存在无证据结论"
python -m projects.researchpilot.cli evolve review-pair \
  --pair-id <pair-id> --decision approve
python -m projects.researchpilot.cli evolve export \
  --kind dpo --output artifacts/evolution/dpo.jsonl
```

## 发布门禁

训练或 Prompt/Harness 变更后，先在冻结评测集上运行并记录指标：

```powershell
python -m projects.researchpilot.cli evolve experiment \
  --name prompt-v2 --policy-version live-v2 \
  --dataset-version eval-v1 --metrics artifacts/evolution/metrics.json \
  --status candidate
```

只有任务成功率、Claim 支持率、引用精度和成本都满足团队门槛，才把实验标为 `promoted`。
当前项目只记录实验元数据，不自动修改 Prompt、训练模型或自动发布版本。
