"""可离线复现的多 Agent 演示适配器，不访问模型或搜索服务。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .live_agents import LiveResearchTeam


class DeterministicSearch:
    def search(self, query: str) -> list[dict[str, Any]]:
        slug = hashlib.sha256(query.encode("utf-8")).hexdigest()[:8]
        return [{"title": f"演示来源：{query[:60]}",
                 "url": f"https://demo-source-{slug}.example.org/research",
                 "content": f"这是固定演示语料，支持研究子问题：{query}。它不代表真实网页搜索结果。",
                 "score": 0.9}]


class DeterministicModel:
    """按角色返回固定结果，但让同一真实多 Agent Harness 负责流程控制。"""

    def complete(self, messages: list[dict[str, Any]], *,
                 tools: list[dict[str, Any]] | None = None,
                 temperature: float = 0.1) -> dict[str, Any]:
        del temperature
        system = messages[0]["content"]
        if "研究主管" in system:
            content = json.dumps({"tasks": [
                {"id": "source_primary", "focus": "查找一手资料和官方技术说明",
                 "search_query": "一手来源 官方技术说明"},
                {"id": "source_independent", "focus": "查找独立来源并交叉核对核心事实",
                 "search_query": "独立来源 交叉核对"},
            ]}, ensure_ascii=False)
            return {"message": {"role": "assistant", "content": content},
                    "finish_reason": "stop", "usage": {}}
        if "就绪度检查员" in system:
            content = json.dumps({"ready": True, "gaps": [],
                                  "reason": "固定演示 Claim 覆盖演示问题。"}, ensure_ascii=False)
            return {"message": {"role": "assistant", "content": content},
                    "finish_reason": "stop", "usage": {}}
        if tools:
            tool_messages = [item for item in messages if item.get("role") == "tool"]
            if not tool_messages:
                user_content = messages[-1]["content"]
                query_line = next((line for line in user_content.splitlines()
                                   if line.startswith("初始搜索词：")), "初始搜索词：演示研究")
                query = query_line.removeprefix("初始搜索词：")
                call_id = "demo-search-" + hashlib.sha256(query.encode()).hexdigest()[:8]
                return {"message": {"role": "assistant", "content": None, "tool_calls": [{
                    "id": call_id, "type": "function", "function": {
                        "name": "web_search", "arguments": json.dumps({"query": query})}}]},
                    "finish_reason": "tool_calls", "usage": {}}
            tool_payload = json.loads(tool_messages[-1]["content"])
            ids = [item["id"] for item in tool_payload.get("evidence", [])]
            content = json.dumps({"claims": [{
                "statement": "演示来源支持该子问题中的核心事实，但此内容不是实际网页结论。",
                "evidence_ids": ids}]}, ensure_ascii=False)
            return {"message": {"role": "assistant", "content": content},
                    "finish_reason": "stop", "usage": {}}
        user = json.loads(messages[-1]["content"])
        if "事实核验员" in system:
            reviews = [{"claim_id": claim["id"], "verdict": "supported",
                        "reason": "固定演示资料与 Claim 相符。",
                        "evidence_ids": claim["evidence_ids"]}
                       for claim in user.get("claims", [])]
            content = json.dumps({"reviews": reviews}, ensure_ascii=False)
        else:
            claim = user["verified_claims"][0]
            content = (f"在固定演示流程中，研究主管分解问题，研究员并行获取来源，"
                       f"核验员检查证据，写作员使用已核验 Claim [{claim['evidence_ids'][0]}]。"
                       "这段输出用于展示控制流，不是事实研究答案。")
        return {"message": {"role": "assistant", "content": content},
                "finish_reason": "stop", "usage": {}}


def run_demo(output: str | Path) -> dict[str, Any]:
    team = LiveResearchTeam(DeterministicModel(), DeterministicSearch(), output,
                            max_workers=2, max_model_calls=16, max_searches=4)
    return team.run("演示研究问题：如何让多 Agent 研究流程留下可核查的执行记录？")
