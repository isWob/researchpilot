# ResearchPilot

ResearchPilot 是研究型 Agent Harness，提供确定性离线模式和真实模型多 Agent 模式。它面向资料检索、交叉核对、综合回答、失败恢复和结果验收等长任务，重点记录每个角色的工具使用、证据来源、核验状态和运行预算。

离线模式不需要密钥，适合学习和回归。`live` 模式使用 OpenAI 兼容 Chat Completions 和 Tavily Search，运行 Supervisor、多个并行 Researcher、Fact Checker 和 Writer。模型密钥通过环境变量提供，不写入仓库。真实服务调用尚需使用者自己的密钥和数据授权配置。

## 一分钟运行

从仓库根目录执行：

```powershell
python -m projects.researchpilot.cli demo --output projects/researchpilot/artifacts/demo --new
```

也可以直接运行脚本入口：

```powershell
python projects/researchpilot/run.py demo --output projects/researchpilot/artifacts/demo --new
```

运行结果会写入指定目录：

| 文件 | 内容 |
| --- | --- |
| `run.json` | 任务完成顺序、状态和结果摘要 |
| `trace.jsonl` | 每次派发、观察、回填、恢复和停止事件 |
| `evaluation.json` | 指标、分母、冲突和失败类别 |
| `checkpoint.json` | 可恢复的完整 Agent 状态 |
| `report.md` | 带来源和冲突说明的研究报告 |

运行测试：

```powershell
python -m unittest discover -s projects/researchpilot/tests -v
```

## 运行三个对照场景

```powershell
python -m projects.researchpilot.cli benchmark --output projects/researchpilot/artifacts/benchmark --new
```

对照包含正常运行、服务端已保存但客户端超时的未知结果恢复、预算为 3 的受限运行。预算数字表示离线任务调度单位，不是模型 token、费用或真实搜索次数。

无密钥地演示完整多 Agent 流程：

```powershell
uv run --project projects/researchpilot python projects/researchpilot/run.py team-demo --output projects/researchpilot/artifacts/multiagent-demo --new
```

这个命令会让固定 fake model 驱动真实的多 Agent 编排逻辑，生成四个角色的 trace、证据、引用报告和评测文件。它验证流程与接口，不代表真实模型质量。

## 真实模型多 Agent 模式

从 `.env.example` 复制出本地 `.env`，填写 OpenAI 兼容服务和 Tavily Key。不要把 `.env` 或密钥发进聊天、日志和代码仓库。

```powershell
Copy-Item projects/researchpilot/.env.example projects/researchpilot/.env
uv sync --project projects/researchpilot
uv run --project projects/researchpilot python projects/researchpilot/run.py live --question "比较 Python Agent 框架中的状态持久化方案，并提供来源" --output projects/researchpilot/artifacts/live-demo --new --allow-remote-data-upload
```

远端模型会接收研究问题和网页片段。只有确认组织的数据政策允许后才使用 `--allow-remote-data-upload`。本地模型地址可使用 `http://localhost`，不会要求该开关。每个运行目录写入 `run.json`、`evidence.json`、`evaluation.json`、`report.md` 和脱敏元数据 `trace.jsonl`。trace 不保存提示词正文、API Key 或网页摘录。

多 Agent 流程如下：

```text
Supervisor 生成 2–5 个研究任务
  → 多个 Researcher 并发运行，各自通过 web_search 工具取证
  → Fact Checker 独立核验 Claim 与 Evidence
  → Writer 仅根据已支持的 Claim 撰写带引用报告
```

Live 模式最多运行两轮研究。第一轮核验后仍有 `uncertain` 或 `contradicted` Claim 时，Supervisor 会根据证据缺口生成新任务，Researcher 再次检索，之后重新核验。每轮都受全局模型和搜索预算限制，新增任务 ID 会避免和旧任务冲突。离线模式继续保留固定 DAG，用于稳定回归和故障恢复实验。

Live Supervisor 计划中的任务可带 `depends_on`。运行时会按 ready 波次并行执行无依赖任务，依赖全部成功后才释放后继任务。依赖失败会阻塞后继节点并写入 trace，下一轮 Replan 可以根据未解决 Claim 生成新的节点和依赖，这构成动态 DAG。

主管任务数、单研究员搜索次数、全局模型调用预算、全局搜索预算、上下文字符数和并发数都有上限。研究网页内容被明确标记为不可信资料，不能当作系统指令。证据编号由 URL 的哈希生成，研究员只能引用本次实际拿到的编号，核验员再次检查 Claim 对应的证据。

## HTTP API

服务以 Bearer 密钥鉴权并限制并发研究数。配置 `.env` 后在仓库根目录运行：

```powershell
uv run --project projects/researchpilot uvicorn projects.researchpilot.service:app --host 127.0.0.1 --port 8000 --env-file projects/researchpilot/.env
```

接口为 `GET /health` 和 `POST /v1/research`。请求体只接收研究问题，客户端不能更改模型地址、搜索服务、工具或预算。公网部署需接 TLS 反向代理、密钥管理、调用方限流、网络出口策略和监控。当前服务原型默认绑定本机地址，需经过组织安全与运维审查后再进入生产环境。

容器从仓库根目录构建：

```powershell
docker build -f projects/researchpilot/Dockerfile -t researchpilot .
```

## 系统结构

```mermaid
flowchart TD
    U[研究问题] --> E[ResearchPilotEngine]
    E --> S[DagScheduler\n依赖、并发、预算、停止条件]
    S --> R[ScriptedResearcher\n离线研究员适配器]
    R --> L[EvidenceLedger\n来源版本、声明、冲突]
    L --> E
    E --> P[RunStore\n原子 checkpoint + JSONL trace]
    E --> V[Evaluation\n成功率、证据覆盖、来源精度]
    V --> O[report.md / evaluation.json]
```

### 任务 DAG

```text
official_museum ─┐
                 ├─> compare ─┐
community_check ─┘            │
transport ────────────────────┼─> synthesis ─> audit
budget ───────────────────────┘
```

每个节点由 `ResearchTask` 描述，包含依赖、优先级、预算成本、期望来源和故障模式。调度器只会在依赖任务完成后放行节点，并按优先级选择有限数量的任务。任务结果不是一段无结构文本，而是 `ResearchResult`，其中包含 `Evidence`、`Claim`、operation_id 和状态。

## 一次运行的执行链

1. `DagScheduler.ready` 找到依赖已满足的任务。
2. 调度器检查剩余预算，最多选择 `max_workers` 个任务。
3. 引擎为每个任务生成稳定的 `operation_id`，并记录 `task_dispatched`。
4. `ThreadPoolExecutor` 并发调用研究员。这个并发只用于演示调度边界，固定语料不会伪造网络收益。
5. 研究员返回带来源版本和声明的结果。引擎把结果写入证据账本，并把声明和证据 ID 关联起来。
6. 账本按 `(subject, predicate)` 分组检测冲突。官方页面和旅游资讯站给出的开放时间不同，报告会保留两条证据并说明采用第一方资料的理由。
7. 每轮完成后写入原子 checkpoint。写入流程是临时文件、`fsync`、`os.replace`，不会直接覆盖正在使用的 checkpoint。
8. 客户端收到 `unknown` 时按同一个 operation_id 回读。若服务端已经保存结果，直接回填此前结果，避免重复执行。
9. 达到预算、deadline、最大轮数或所有必需任务完成时，写入停止事件和评测结果。

## 关键设计

### 1. 证据账本和声明绑定

`Evidence` 保存来源 ID、URL、版本、摘录、可信度和事实字段。`Claim` 保存主题、谓词、值和 `evidence_ids`。账本可以回答三个面试中很重要的问题：

- 这个结论来自哪份资料的哪个版本？
- 同一事实是否出现互相冲突的值？
- 结论有没有证据，还是模型自己补写的？

系统不会因为第二份资料较晚到达就静默覆盖第一份资料。冲突留在报告中，并由可信度策略选择当前采用值。

### 2. 幂等身份和未知结果恢复

`tool_call_id` 只关联一条消息中的工具请求与反馈。ResearchPilot 额外生成稳定的 `operation_id`，它由任务 ID、目标和期望来源计算得到，并跨重试保存在 checkpoint 中。

`unknown_after_commit` 场景先保存结果，再返回“请求超时”。引擎收到未知状态后执行回读。回读命中时，trace 中会出现 `recovery_readback`、`recovery_succeeded` 和 `idempotent_reuse`。如果回读没有结果，系统才把任务留给重试策略。这样可以区分“反馈丢了”和“操作没有发生”。

### 3. 可恢复状态

checkpoint 保存问题、任务定义、结果、证据、声明、操作缓存、尝试次数、预算消耗和轮次。用 `resume` 可以从暂停轮次继续：

```powershell
python -m projects.researchpilot.cli demo --output projects/researchpilot/artifacts/pause --stop-after-round 1
python -m projects.researchpilot.cli resume --output projects/researchpilot/artifacts/pause
```

恢复时不会把已经完成的任务重新派发。若某个操作的反馈丢失，操作缓存和 operation_id 仍能支持回读。

### 4. 评测口径

`evaluation.json` 明确记录指标分母：

- 任务成功率 = 已完成必需任务数 / 必需任务数。
- 证据覆盖率 = 有至少一个证据 ID 的声明数 / 全部声明数。
- 来源精度 = 期望来源 ID 中实际观察到的来源数 / 实际观察到的来源数。
- 冲突数量 = 出现多个不同值的主题和谓词组合数。
- 预算利用率 = 已使用调度预算 / 配置预算。

Live 模式还会执行程序侧 Claim 校验。模型提交的 evidence ID 必须存在于本次检索证据，孤立引用会被移除并计入 `orphaned_evidence_links`。评测还记录研究员失败率和被程序拒绝的 Claim 数量。模型核验结果仍需要人工抽样复核。

Live 结果还会记录 `research_rounds`、`research_wall_clock_ms`、来源域名数量和多来源 Claim 覆盖率。不同域名只能作为来源分散度的信号，不能直接证明来源独立。

固定离线语料只能验证 harness 的控制流和数据一致性。它不能证明真实搜索质量、模型效果、网络延迟、token 费用或泛化准确率。报告中的本机耗时也只用于排查，不当作线上性能结论。

## 代码导航

- `models.py`：任务、证据、声明、结果和 AgentState。
- `scheduler.py`：依赖图、有限并发、预算和阻塞判定。
- `researcher.py`：固定语料、结果构造和未知结果模拟。
- `evidence.py`：来源去重、声明支持关系和冲突检测。
- `engine.py`：harness 主循环、并发执行、恢复和报告生成。
- `persistence.py`：原子 checkpoint 和追加式 trace。
- `evaluation.py`：带分母的离线评测。
- `cli.py`：demo、resume、benchmark 命令。
- `tests/test_researchpilot.py`：正常、预算受限、暂停恢复、瞬时失败重试和未知结果回读测试。

## 面试讲解提纲

可以按以下顺序讲项目：

1. 先说明问题：研究 Agent 的难点不只是让模型调用搜索，而是让长任务在依赖、冲突、超时和进程中断后仍然可解释、可恢复。
2. 画出 DAG，说明主管只决定任务何时可执行，研究员只负责取得带证据的结果。
3. 展示 `trace.jsonl` 中的一次派发、结果回填和 `recovery_readback`，解释为什么未知结果不能直接重试。
4. 展示 `report.md` 中保留的开放时间冲突，说明证据账本避免“最后写入覆盖事实”。
5. 展示 `evaluation.json` 的分母和预算受限对照，说明成功率和证据覆盖率是两类不同指标。
6. 说明当前实现是离线 Harness 原型，真实模型和搜索服务可以通过研究员适配器接入，离线结果不冒充线上质量或成本。
