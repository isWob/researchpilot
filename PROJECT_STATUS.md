# ResearchPilot 项目状态

更新时间：2026-12-23

## 两种运行模式

### 离线 Harness 模式

- 研究问题映射到 DAG 任务，调度器支持依赖、并发、预算、最大轮数和停止条件。
- Evidence Ledger 关联来源版本、摘录和 Claim，发现冲突并生成报告。
- 稳定 operation_id、幂等缓存、未知结果回读、原子 checkpoint 和 resume。
- 输出 JSONL trace 与带分母的任务成功率、证据覆盖、来源精度和失败统计。

### 真实模型多 Agent 模式

- OpenAI 兼容 Chat Completions 模型适配器，Tavily 网页搜索适配器。
- Supervisor 生成 2–5 个互补研究任务。
- Fact Checker 发现 uncertain/contradicted Claim 时，最多触发第二轮补充研究，Supervisor 根据证据缺口生成新任务。
- 并行 Researcher 通过受限 `web_search` 工具取证，并生成带证据 ID 的 Claim。
- Fact Checker 独立核验 Claim 与来源片段。
- Writer 只基于核验支持的 Claim 输出带引用报告。
- 全局模型调用和搜索预算、研究员调用上限、上下文上限、有限并发、引用验证、模型用量统计和无密钥 fake model 测试。
- 增加程序侧 Claim 证据校验，过滤不存在的 evidence ID，并记录孤立引用、研究员失败率和被拒 Claim 数量。
- 记录来源域名数量、Claim 的多来源覆盖率和研究轮数。来源域名不同不等于来源完全独立。
- FastAPI Bearer 鉴权服务、并发限制、Dockerfile、受限 Compose 配置。
- 研究员、核验员和写作者的消息超过上下文限制时，会保留系统指令和最近交互，将较早内容替换成确定性摘要，并在 trace/evaluation 中记录压缩次数。
- Live Supervisor 计划支持 `depends_on`。Researcher 按 ready 波次执行动态 DAG，依赖成功后才释放后继任务，失败依赖会产生 blocked 节点，并记录 `dag_wave_started`、`dag_wave_finished` 和 `dag_dependency_blocked`。
- 新增 `evolution.py` 和 `cli evolve`，支持从运行产物采集轨迹、程序分类失败、人工审核样本、登记偏好比较对、导出审核后的 SFT/评测/DPO JSONL，并记录策略版本、数据集版本和评测实验。未审核轨迹不会进入默认训练导出。
- `team-demo` 使用 fake model 无密钥运行完整多角色流程并生成可审查 trace。

## 运行

离线运行和测试：

```powershell
uv sync --project projects/researchpilot --extra dev
uv run --project projects/researchpilot python -B -m unittest discover -s projects/researchpilot/tests -v
uv run --project projects/researchpilot python projects/researchpilot/run.py benchmark --output projects/researchpilot/artifacts/benchmark --new
```

真实模型研究：

```powershell
Copy-Item projects/researchpilot/.env.example projects/researchpilot/.env
# 在本地 .env 填写 RESEARCHPILOT_BASE_URL、RESEARCHPILOT_API_KEY、RESEARCHPILOT_MODEL 和 TAVILY_API_KEY
uv run --project projects/researchpilot python projects/researchpilot/run.py live --question "研究一个问题并列出来源" --output projects/researchpilot/artifacts/live-demo --new --allow-remote-data-upload
```

只有当模型服务为远程地址且确认允许发送研究问题和网页片段时，才传 `--allow-remote-data-upload`。该模式会调用真实服务，可能产生费用。

## 验证记录

自动化测试覆盖离线调度和恢复、fake model 多 Agent 流程、动态补充研究轮次、程序侧 Claim 证据校验、HTTP 鉴权、请求预算、工具响应和结果产物。当前为 14 项测试，所有验证都没有使用真实模型 Key。

离线 demo 的 7/7 任务成功和证据覆盖率描述固定样例的程序结果。真实模式中的 Claim 支持率来自另一个模型核验员的判断，不是人工标注的准确率。真实运行结果必须单独记录模型名、问题集、prompt 版本、调用预算和人工抽样复核。

## 重要边界

- 真实搜索与模型运行代码已实现，尚未用用户供应商凭据完成端到端线上调用。
- 模型调用预算按请求数限制，未给出 token 或金钱硬上限。返回的 token usage 可记录，但调用前不能准确预测账单。
- Web 搜索结果是外部不可信内容。提示词说明了该边界，但不能保证模型永不受提示注入影响。
- 当前 live 多 Agent 运行结果写入本地文件，没有分布式任务队列、跨实例锁、用户级限额和交互式续跑。
- 服务默认建议仅绑定 localhost。公网部署需 TLS、独立鉴权、边缘限流、密钥轮换、审计留存策略、出口控制和组织安全审查。
- 目前使用固定搜索提供方和自定义多 Agent 协调器。ResearchPilot 没有使用 LangGraph。

## 简历准确表述

**ResearchPilot｜多 Agent 研究系统与 Agent Harness（Python）**

- 实现 Supervisor 动态任务拆分、并行 Researcher 网页检索、Fact Checker 证据核验和 Writer 引用报告的多 Agent 流程。
- 开发 OpenAI 兼容模型与 Tavily Search adapter，加入 JSON 输入校验、工具权限限制、调用/搜索/上下文预算、并发控制和引用 ID 校验。
- 保留确定性离线 Harness，用 DAG、operation_id、未知结果回读、原子 checkpoint 和 trace 验证调度与恢复边界。
- 使用 fake model 验证多角色调用链和输出工件；真实模型准确率和线上成本需配置凭据后另行评测。
