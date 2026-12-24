from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from projects.researchpilot.engine import ResearchPilotEngine, run_demo
from projects.researchpilot.models import RunConfig
from projects.researchpilot.researcher import build_tasks


class ResearchPilotTests(unittest.TestCase):
    def test_normal_run_has_dag_evidence_and_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            state = run_demo(directory)
            self.assertEqual(state.status, "completed")
            self.assertEqual(state.completed_order[-1], "audit")
            metrics = json.loads((Path(directory) / "evaluation.json").read_text(encoding="utf-8"))
            self.assertEqual(metrics["task_success_rate"], 1.0)
            self.assertEqual(metrics["evidence_coverage"], 1.0)
            self.assertEqual(metrics["conflict_count"], 1)
            self.assertTrue((Path(directory) / "trace.jsonl").exists())

    def test_unknown_result_is_recovered_by_operation_id(self):
        with tempfile.TemporaryDirectory() as directory:
            state = run_demo(directory, failure_mode="unknown_after_commit")
            self.assertEqual(state.status, "completed")
            self.assertEqual(state.cache_hits, 1)
            trace = (Path(directory) / "trace.jsonl").read_text(encoding="utf-8")
            self.assertIn("recovery_readback", trace)
            self.assertIn("recovery_succeeded", trace)

    def test_budget_stops_without_claiming_success(self):
        with tempfile.TemporaryDirectory() as directory:
            state = run_demo(directory, budget=3)
            self.assertEqual(state.status, "budget_exceeded")
            metrics = json.loads((Path(directory) / "evaluation.json").read_text(encoding="utf-8"))
            self.assertLess(metrics["task_success_rate"], 1.0)
            self.assertEqual(metrics["budget_used"], 3)

    def test_checkpoint_pause_and_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            state = ResearchPilotEngine(directory, RunConfig(budget=10),
                                        tasks=build_tasks()).run(stop_after_round=1)
            self.assertEqual(state.status, "paused")
            resumed = ResearchPilotEngine.resume(directory, RunConfig(budget=10)).run()
            self.assertEqual(resumed.status, "completed")
            self.assertEqual(resumed.completed_order[-1], "audit")

    def test_transient_failure_retries_with_new_attempt_same_operation(self):
        with tempfile.TemporaryDirectory() as directory:
            state = run_demo(directory, failure_mode="transient")
            self.assertEqual(state.status, "completed")
            self.assertEqual(state.attempts["audit"], 2)
            metrics = json.loads((Path(directory) / "evaluation.json").read_text(encoding="utf-8"))
            self.assertEqual(metrics["failure_categories"].get("task_failed"), 1)


if __name__ == "__main__":
    unittest.main()
