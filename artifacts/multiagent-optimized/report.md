# ResearchPilot 研究报告

运行状态：completed

研究问题：演示研究问题：如何让多 Agent 研究流程留下可核查的执行记录？

## 结论

在固定演示流程中，研究主管分解问题，研究员并行获取来源，核验员检查证据，写作员使用已核验 Claim [E488099347c64]。这段输出用于展示控制流，不是事实研究答案。

## 来源

- [E2dedc84889f0] [演示来源：独立来源 交叉核对](https://demo-source-6a80d9c5.example.org/research)
  - 研究任务：source_independent，来源域名：demo-source-6a80d9c5.example.org
- [E488099347c64] [演示来源：一手来源 官方技术说明](https://demo-source-20c32f9e.example.org/research)
  - 研究任务：source_primary，来源域名：demo-source-20c32f9e.example.org

## 多 Agent 执行摘要

- 模型调用：7/16
- 网页搜索：2/4
- 证据数量：2
- 角色包含 Supervisor、并行 Researcher、Fact Checker 和 Writer。
- 网页结果可能过期或不完整，重要信息应回到来源页面核对。