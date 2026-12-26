from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from projects.researchpilot.demo_team import run_demo
from projects.researchpilot.live_agents import LiveResearchTeam


class FakeSearch:
    def __init__(self):
        self.calls = 0
    def search(self, query: str):
        self.calls += 1
        slug = f"topic-{self.calls}"
        return [{"title": f"Source for {query}", "url": f"https://example.test/{slug}",
                 "content": f"Verified example fact about {query}.", "score": 0.91}]


class FailInitialSearch(FakeSearch):
    def __init__(self):
        super().__init__()
        import threading
        self.lock = threading.Lock()

    def search(self, query: str):
        with self.lock:
            self.calls += 1
            call = self.calls
        if call <= 2:
            raise RuntimeError("temporary search outage")
        slug = f"topic-{call}"
        return [{"title": f"Source for {query}", "url": f"https://example.test/{slug}",
                 "content": f"Verified example fact about {query}.", "score": 0.91}]


class FakeClient:
    def complete(self, messages, *, tools=None, temperature=0.1):
        system = messages[0]["content"]
        if tools:
            tool_messages = [item for item in messages if item.get("role") == "tool"]
            if not tool_messages:
                return {"message": {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "search-1", "type": "function", "function": {
                        "name": "web_search", "arguments": json.dumps({"query": "example research"})}}]},
                    "finish_reason": "tool_calls", "usage": {"total_tokens": 2}}
            payload = json.loads(tool_messages[-1]["content"])
            evidence_ids = [item["id"] for item in payload["evidence"]]
            return {"message": {"role": "assistant", "content": json.dumps({"claims": [{
                "statement": "The source supports the example fact.",
                "evidence_ids": evidence_ids}]})}, "finish_reason": "stop",
                "usage": {"total_tokens": 3}}
        user = messages[-1]["content"]
        if "研究主管" in system:
            tasks = [{"id": "topic_one", "focus": "核对研究问题的第一项资料", "search_query": "topic one"},
                     {"id": "topic_two", "focus": "核对研究问题的第二项资料", "search_query": "topic two"}]
            content = json.dumps({"tasks": tasks}, ensure_ascii=False)
        elif "就绪度检查员" in system:
            content = json.dumps({"ready": True, "gaps": [],
                                  "reason": "已核验 Claim 覆盖示例问题。"}, ensure_ascii=False)
        elif "事实核验员" in system:
            payload = json.loads(user)
            content = json.dumps({"reviews": [{"claim_id": claim["id"],
                "verdict": "supported", "reason": "给定资料明确支持该结论。",
                "evidence_ids": claim["evidence_ids"]} for claim in payload["claims"]]},
                ensure_ascii=False)
        else:
            payload = json.loads(user)
            evidence_id = payload["verified_claims"][0]["evidence_ids"][0]
            content = f"研究结果由来源支持 [{evidence_id}]。"
        return {"message": {"role": "assistant", "content": content},
                "finish_reason": "stop", "usage": {"total_tokens": 4}}


class FollowupClient:
    def __init__(self):
        self.supervisor_calls = 0
        self.fact_check_calls = 0
        self.readiness_calls = 0

    def complete(self, messages, *, tools=None, temperature=0.1):
        system = messages[0]["content"]
        if "研究主管" in system:
            self.supervisor_calls += 1
            prefix = "initial" if self.supervisor_calls == 1 else "followup"
            return {"message": {"role": "assistant", "content": json.dumps({"tasks": [
                {"id": f"{prefix}_one", "focus": "核对指定研究主张的来源证据",
                 "search_query": f"{prefix} source one"},
                {"id": f"{prefix}_two", "focus": "寻找独立资料交叉验证研究主张",
                 "search_query": f"{prefix} source two"},
            ]}, ensure_ascii=False)}, "finish_reason": "stop", "usage": {}}
        if "就绪度检查员" in system:
            self.readiness_calls += 1
            ready = self.supervisor_calls > 1
            return {"message": {"role": "assistant", "content": json.dumps({
                "ready": ready,
                "gaps": [] if ready else ["初轮 Claim 需要独立来源交叉核验。"],
                "reason": "补充来源后覆盖度达到要求。" if ready else "仍有关键 Claim 未被支持。",
            }, ensure_ascii=False)}, "finish_reason": "stop", "usage": {}}
        if tools:
            task_text = messages[-1]["content"]
            prior_tools = [item for item in messages if item.get("role") == "tool"]
            if not prior_tools:
                query = "followup confirmation source" if "补充研究上下文" in task_text else "initial source"
                return {"message": {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "search-" + query.replace(" ", "-"), "type": "function", "function": {
                        "name": "web_search", "arguments": json.dumps({"query": query})}}]},
                    "finish_reason": "tool_calls", "usage": {}}
            evidence_ids = [item["id"] for item in json.loads(prior_tools[-1]["content"]).get("evidence", [])]
            return {"message": {"role": "assistant", "content": json.dumps({"claims": [{
                "statement": "待核验研究主张有来源摘录支持。", "evidence_ids": evidence_ids}]},
                ensure_ascii=False)}, "finish_reason": "stop", "usage": {}}
        if "事实核验员" in system:
            self.fact_check_calls += 1
            payload = json.loads(messages[-1]["content"])
            verdict = "uncertain" if self.fact_check_calls == 1 else "supported"
            return {"message": {"role": "assistant", "content": json.dumps({"reviews": [
                {"claim_id": claim["id"], "verdict": verdict,
                 "reason": "初轮来源不足，补充研究后有独立域名来源支持。",
                 "evidence_ids": claim["evidence_ids"]} for claim in payload["claims"]]},
                ensure_ascii=False)}, "finish_reason": "stop", "usage": {}}
        payload = json.loads(messages[-1]["content"])
        evidence_id = payload["verified_claims"][0]["evidence_ids"][0]
        return {"message": {"role": "assistant", "content": f"已核验结论 [{evidence_id}]。"},
                "finish_reason": "stop", "usage": {}}


class LiveAgentTeamTests(unittest.TestCase):
    def test_all_researchers_failing_triggers_replan_and_partial_result(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "failed-wave-replan"
            team = LiveResearchTeam(FollowupClient(), FailInitialSearch(), output,
                                    max_workers=2, max_model_calls=30,
                                    max_searches=8, max_research_rounds=2)
            result = team.run("请交叉核对一个研究结论")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["research_rounds"], 2)
            self.assertTrue(result["report_readiness"]["ready"])
            trace = (output / "trace.jsonl").read_text(encoding="utf-8")
            self.assertIn("research_wave_no_evidence", trace)
            self.assertIn("research_round_started", trace)

    def test_researcher_round_replans_when_fact_checker_marks_claim_uncertain(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "replan"
            team = LiveResearchTeam(FollowupClient(), FakeSearch(), output,
                                    max_workers=2, max_model_calls=30,
                                    max_searches=8, max_research_rounds=2)
            result = team.run("请交叉核对一个研究结论")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["research_rounds"], 2)
            self.assertGreaterEqual(len(result["plan"]), 4)
            self.assertGreaterEqual(result["metrics"]["unique_source_domains"], 1)
            trace = (output / "trace.jsonl").read_text(encoding="utf-8")
            self.assertIn("research_round_started", trace)
            self.assertIn("followup", trace)

    def test_programmatic_claim_validation_rejects_orphan_evidence_links(self):
        claims, metrics = LiveResearchTeam._validate_claims(
            [{"id": "c1", "statement": "claim", "evidence_ids": ["E-valid", "E-missing"]}],
            {"E-valid": {"id": "E-valid"}},
        )
        self.assertEqual(claims[0]["evidence_ids"], ["E-valid"])
        self.assertEqual(claims[0]["program_status"], "supported_by_link")
        self.assertEqual(metrics["orphaned_evidence_links"], 1)

    def test_offline_team_demo_creates_reviewable_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            result = run_demo(Path(temp) / "offline-team")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["search_calls"], 2)
            self.assertEqual({item["role"] for item in result["agents"]}, {"researcher"})
            self.assertEqual(result["metrics"]["citation_precision"], 1.0)
            self.assertTrue((Path(temp) / "offline-team" / "trace.jsonl").is_file())

    def test_supervisor_parallel_research_fact_checker_writer_flow(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "run-1"
            team = LiveResearchTeam(FakeClient(), FakeSearch(), output,
                                    max_workers=2, max_model_calls=20, max_searches=5)
            result = team.run("请研究一个示例问题")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(len(result["agents"]), 2)
            self.assertEqual(result["search_calls"], 2)
            self.assertEqual(len(result["evidence"]), 2)
            self.assertIn("[E", result["answer"])
            trace = (output / "trace.jsonl").read_text(encoding="utf-8")
            self.assertIn('"agent_role": "supervisor"', trace)
            self.assertIn('"agent_role": "researcher"', trace)
            self.assertIn('"agent_role": "fact_checker"', trace)
            self.assertIn('"agent_role": "writer"', trace)
            self.assertNotIn("研究问题：", trace)
            self.assertTrue((output / "evidence.json").is_file())
            metrics = json.loads((output / "evaluation.json").read_text(encoding="utf-8"))
            self.assertEqual(metrics["claim_support_rate"], 1.0)
            self.assertEqual(metrics["citation_precision"], 1.0)
            self.assertTrue((output / "report.md").is_file())


if __name__ == "__main__":
    unittest.main()
