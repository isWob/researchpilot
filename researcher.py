"""离线、确定性的研究员和研究任务模板。

这里用小型本地语料代替搜索 API。接口与真实 Agent 中的 researcher adapter
相同，因此可以在不暴露密钥的情况下演示调度、证据绑定和恢复。
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from typing import Mapping, Protocol

from .models import Evidence, ResearchResult, ResearchTask, Claim


QUESTION = "为一名游客规划杭州两日文化行程，预算约 1500 元，每天步行不超过 8 公里。"


class ResearcherAdapter(Protocol):
    """真实搜索或模型研究员需要实现的最小接口。"""

    def execute(self, task: ResearchTask, attempt: int,
                known_evidence: Mapping[str, Evidence]) -> ResearchResult: ...

    def recover(self, op_id: str) -> ResearchResult | None: ...


def build_tasks(failure_mode: str = "none") -> dict[str, ResearchTask]:
    return {
        "official_museum": ResearchTask(
            id="official_museum", title="核对官方博物馆信息",
            goal="取得浙江省博物馆开放时间和个人预约要求的第一方来源",
            priority=10, expected_sources=["zjmuseum-official"],
        ),
        "transport": ResearchTask(
            id="transport", title="核对公共交通与步行",
            goal="取得龙翔桥到文化景点的公共交通和步行估计",
            priority=20, expected_sources=["hangzhou-transport"],
        ),
        "budget": ResearchTask(
            id="budget", title="拆分预算约束",
            goal="把用户给出的预算拆成住宿、餐饮、交通和门票上限",
            priority=30, expected_sources=["user-brief"],
        ),
        "community_check": ResearchTask(
            id="community_check", title="交叉核对开放时间",
            goal="寻找第二来源，主动暴露可能的开放时间冲突",
            priority=40, expected_sources=["hangzhou-blog"],
        ),
        "compare": ResearchTask(
            id="compare", title="比较并标注冲突",
            goal="比较第一方与第二方信息，保留冲突而不是静默覆盖",
            depends_on=["official_museum", "community_check"], priority=50,
        ),
        "synthesis": ResearchTask(
            id="synthesis", title="生成有证据的行程方案",
            goal="结合交通、预算和已核对的开放时间生成两日方案",
            depends_on=["transport", "budget", "compare"], priority=60,
        ),
        "audit": ResearchTask(
            id="audit", title="验收证据和停止条件",
            goal="检查每个关键结论是否有来源，报告冲突与未知项",
            depends_on=["synthesis"], priority=70,
            failure_mode=failure_mode,
        ),
    }


def operation_id(task: ResearchTask) -> str:
    """生成幂等的操作 ID，便于跨重试恢复。"""
    material = json.dumps({"task": task.id, "goal": task.goal,
                           "sources": task.expected_sources}, sort_keys=True)
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]
    return f"research:{task.id}:{digest}"


class ScriptedResearcher:
    """可重复的离线研究执行器。

    ``operation_cache`` 由 AgentState 持久化，体现幂等身份跨重试保留。
    ``unknown_after_commit`` 会在保存结果后丢掉反馈，供恢复测试使用。
    """

    def __init__(self, operation_cache: dict[str, ResearchResult]) -> None:
        self.operation_cache = operation_cache

    def recover(self, op_id: str) -> ResearchResult | None:
        cached = self.operation_cache.get(op_id)
        if cached is None:
            return None
        restored = copy.deepcopy(cached)
        restored.cache_hit = True
        return restored

    def execute(self, task: ResearchTask, attempt: int,
                known_evidence: Mapping[str, Evidence]) -> ResearchResult:
        op_id = operation_id(task)
        if op_id in self.operation_cache:
            restored = copy.deepcopy(self.operation_cache[op_id])
            restored.cache_hit = True
            restored.attempt = attempt
            return restored

        result = self._build_result(task, op_id, known_evidence, attempt)
        if task.failure_mode == "transient" and attempt == 1:
            return ResearchResult(task.id, "failed", op_id,
                                  error="离线模拟的瞬时搜索失败", attempt=attempt)
        if task.failure_mode == "permanent":
            return ResearchResult(task.id, "failed", op_id,
                                  error="离线模拟的永久权限错误", attempt=attempt)
        # 结果先写入幂等缓存，再决定是否丢失返回反馈。
        self.operation_cache[op_id] = copy.deepcopy(result)
        if task.failure_mode == "unknown_after_commit" and attempt == 1:
            return ResearchResult(task.id, "unknown", op_id,
                                  error="请求超时，服务端状态未知", attempt=attempt)
        return result

    def _build_result(self, task: ResearchTask, op_id: str,
                      known_evidence: Mapping[str, Evidence], attempt: int) -> ResearchResult:
        e = self._evidence_for(task, known_evidence)
        claims: list[Claim] = []
        answer = ""
        if task.id == "official_museum":
            claims.append(Claim("museum-hours-official", "浙江省博物馆孤山馆区",
                                "开放时间", "09:00-17:00（周一闭馆）",
                                "官方页面显示开放日 09:00-17:00，周一闭馆。", [e[0].id]))
            claims.append(Claim("museum-reservation-official", "浙江省博物馆孤山馆区",
                                "个人预约", "个人无需预约",
                                "官方页面说明个人参观无需预约，团队需要预约。", [e[0].id]))
            answer = "已取得第一方开放时间和预约规则。"
        elif task.id == "transport":
            claims.append(Claim("transport-metro", "龙翔桥到孤山馆区", "公共交通",
                                "地铁 1 号线至龙翔桥后步行接驳",
                                "交通资料建议以地铁为主，并把步行段单独计入。", [e[0].id]))
            claims.append(Claim("walk-limit", "本次行程", "步行上限", "8 公里/天",
                                "用户约束要求每天步行不超过 8 公里。", [e[0].id]))
            answer = "已取得交通方式，并保留步行上限。"
        elif task.id == "budget":
            claims.append(Claim("budget-total", "本次行程", "总预算", "约 1500 元",
                                "用户约束中的总预算约为 1500 元，不包含往返杭州的大交通。", [e[0].id]))
            answer = "已拆分住宿、餐饮、交通和门票预算。"
        elif task.id == "community_check":
            claims.append(Claim("museum-hours-community", "浙江省博物馆孤山馆区",
                                "开放时间", "09:30-16:30（周一闭馆）",
                                "旅游资讯站给出不同的停止入馆时间，需回到官方页面确认。", [e[0].id]))
            answer = "第二来源与官方时间存在差异，已保留为冲突证据。"
        elif task.id == "compare":
            answer = "官方与旅游资讯站的入馆时间不一致，方案采用官方信息并提示出发前复核。"
        elif task.id == "synthesis":
            ids = [item.id for item in known_evidence.values()]
            claim = Claim("itinerary-plan", "杭州两日文化行程", "可执行方案",
                          "以龙翔桥为起点，上午博物馆、下午西湖文化景点，公共交通优先",
                          "方案绑定已取得的博物馆、交通和预算证据，冲突项列为出发前确认。",
                          ids)
            claims.append(claim)
            answer = ("第 1 天安排浙江省博物馆与西湖文化景点，第 2 天安排灵隐片区和河坊街，"
                      "每天保留休息时段，步行超限时改用公交或地铁。")
        elif task.id == "audit":
            answer = "验收完成：关键结论均有证据，开放时间冲突已显式披露，未发现无来源断言。"
        duration = {"official_museum": 90, "transport": 70, "budget": 40,
                    "community_check": 80, "compare": 35, "synthesis": 110,
                    "audit": 25}.get(task.id, 50)
        return ResearchResult(task.id, "completed", op_id, answer, e, claims,
                              attempt=attempt, simulated_duration_ms=duration)

    @staticmethod
    def _evidence_for(task: ResearchTask,
                      known_evidence: Mapping[str, Evidence]) -> list[Evidence]:
        if task.id == "official_museum":
            return [Evidence("ev-official-museum", "zjmuseum-official", "浙江省博物馆参观须知",
                              "https://www.zhejiangmuseum.com/visit", "2026-12-01",
                              "开放日 09:00-17:00，16:30停止入馆，周一闭馆，个人无需预约。",
                              {"开放时间": "09:00-17:00（周一闭馆）", "个人预约": "个人无需预约"},
                              trust=0.98, retrieved_by=task.id)]
        if task.id == "transport":
            return [Evidence("ev-transport", "hangzhou-transport", "杭州公共交通资料",
                              "https://www.hzbus.com.cn/guide", "2026-11-20",
                              "龙翔桥为地铁换乘和公交接驳点，路线距离需按米数核对。",
                              {"公共交通": "地铁 1 号线至龙翔桥后步行接驳", "步行上限": "8 公里/天"},
                              trust=0.9, retrieved_by=task.id)]
        if task.id == "budget":
            return [Evidence("ev-user-brief", "user-brief", "用户行程约束",
                              "local://task-brief", "input-v1",
                              "两日游，总预算约 1500 元，不含往返杭州大交通。",
                              {"总预算": "约 1500 元"}, trust=1.0, retrieved_by=task.id)]
        if task.id == "community_check":
            return [Evidence("ev-community", "hangzhou-blog", "杭州景点旅游资讯",
                              "https://example.org/hangzhou-guide", "2026-10-15",
                              "资讯站记录 09:30-16:30，周一闭馆，可能未同步临时调整。",
                              {"开放时间": "09:30-16:30（周一闭馆）"}, trust=0.55,
                              retrieved_by=task.id)]
        # 比较、综合和验收复用已进入上下文的证据，不制造新来源。
        return list(known_evidence.values())
