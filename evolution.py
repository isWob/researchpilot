"""ResearchPilot 的可审核 Agent 自进化数据闭环。

它只采集、分类和导出轨迹，不自动把未审核数据用于训练，也不自动发布新的 Prompt。
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


FAILURE_CATEGORIES = {
    "execution_failure", "budget_exhausted", "researcher_failure",
    "claim_support_low", "citation_error", "dependency_blocked", "completed",
}


class EvolutionStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS trajectory_examples (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL UNIQUE,
                source_dir TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending_review','approved','rejected')),
                failure_category TEXT NOT NULL,
                question TEXT NOT NULL,
                input_json TEXT NOT NULL,
                output_json TEXT NOT NULL,
                trace_json TEXT NOT NULL,
                evaluation_json TEXT NOT NULL,
                reviewer TEXT,
                review_note TEXT,
                created_at REAL NOT NULL,
                reviewed_at REAL
            );
            CREATE INDEX IF NOT EXISTS idx_evolution_status
                ON trajectory_examples(status, failure_category, created_at DESC);
            CREATE TABLE IF NOT EXISTS evolution_experiments (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                dataset_version TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('candidate','promoted','rejected')),
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preference_pairs (
                id TEXT PRIMARY KEY,
                chosen_id TEXT NOT NULL REFERENCES trajectory_examples(id),
                rejected_id TEXT NOT NULL REFERENCES trajectory_examples(id),
                reviewer TEXT NOT NULL,
                rationale TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending_review','approved','rejected')),
                created_at REAL NOT NULL
            );
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def classify(run: dict[str, Any], evaluation: dict[str, Any], trace: list[dict[str, Any]]) -> str:
        error = str(run.get("error", "") or "").lower()
        if run.get("status") not in {"completed", "completed_without_answer"}:
            if "budget" in error or "预算" in error:
                return "budget_exhausted"
            if any(item.get("event") == "dag_dependency_blocked" for item in trace):
                return "dependency_blocked"
            return "execution_failure"
        if evaluation.get("researcher_failure_rate", 0) > 0:
            return "researcher_failure"
        if evaluation.get("citation_precision", 1) < 0.8:
            return "citation_error"
        if evaluation.get("claim_support_rate", 1) < 0.7:
            return "claim_support_low"
        return "completed"

    def ingest_run(self, run_dir: str | Path, *, policy_version: str = "live-v1") -> dict[str, Any]:
        directory = Path(run_dir).resolve()
        run_path = directory / "run.json"
        if not run_path.is_file():
            raise ValueError("run.json not found")
        run = json.loads(run_path.read_text(encoding="utf-8"))
        evaluation_path = directory / "evaluation.json"
        evaluation = json.loads(evaluation_path.read_text(encoding="utf-8")) if evaluation_path.is_file() else {}
        trace = []
        trace_path = directory / "trace.jsonl"
        if trace_path.is_file():
            trace = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        run_id = str(run.get("run_id") or directory.name)
        category = self.classify(run, evaluation, trace)
        example_id = uuid.uuid4().hex
        input_data = {"question": run.get("question", ""), "plan": run.get("plan", [])}
        output_data = {"answer": run.get("answer", ""), "claims": run.get("claims", []),
                       "reviews": run.get("reviews", []), "status": run.get("status")}
        with self._connect() as db:
            db.execute("""INSERT OR REPLACE INTO trajectory_examples
                (id, run_id, source_dir, policy_version, status, failure_category, question,
                 input_json, output_json, trace_json, evaluation_json, created_at)
                VALUES (?, ?, ?, ?, 'pending_review', ?, ?, ?, ?, ?, ?, ?)""", (
                    example_id, run_id, str(directory), policy_version, category,
                    str(run.get("question", ""))[:6000], json.dumps(input_data, ensure_ascii=False),
                    json.dumps(output_data, ensure_ascii=False), json.dumps(trace, ensure_ascii=False),
                    json.dumps(evaluation, ensure_ascii=False), time.time()))
        return {"id": example_id, "run_id": run_id, "category": category,
                "status": "pending_review"}

    def list_examples(self, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        query = "SELECT id, run_id, source_dir, policy_version, status, failure_category, question, reviewer, review_note, created_at FROM trajectory_examples"
        params: list[Any] = []
        if status:
            query += " WHERE status=?"
            params.append(status)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        with self._connect() as db:
            return [dict(row) for row in db.execute(query, params).fetchall()]

    def review(self, example_id: str, decision: str, *, reviewer: str, note: str = "") -> None:
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        with self._connect() as db:
            cursor = db.execute("""UPDATE trajectory_examples
                SET status=?, reviewer=?, review_note=?, reviewed_at=? WHERE id=?""",
                               ("approved" if decision == "approve" else "rejected",
                                reviewer[:200], note[:2000], time.time(), example_id))
            if cursor.rowcount != 1:
                raise KeyError("trajectory example not found")

    def add_preference_pair(self, chosen_id: str, rejected_id: str, *,
                            reviewer: str, rationale: str) -> str:
        if chosen_id == rejected_id or not rationale.strip():
            raise ValueError("preference pair requires distinct examples and rationale")
        pair_id = uuid.uuid4().hex
        with self._connect() as db:
            rows = db.execute("SELECT id, status FROM trajectory_examples WHERE id IN (?, ?)",
                              (chosen_id, rejected_id)).fetchall()
            if len(rows) != 2 or any(row["status"] != "approved" for row in rows):
                raise ValueError("both examples must exist and be approved before pairing")
            prompts = db.execute("SELECT question FROM trajectory_examples WHERE id IN (?, ?)",
                                 (chosen_id, rejected_id)).fetchall()
            if len({row["question"] for row in prompts}) != 1:
                raise ValueError("preference examples must answer the same question")
            db.execute("INSERT INTO preference_pairs VALUES (?, ?, ?, ?, ?, 'pending_review', ?)",
                       (pair_id, chosen_id, rejected_id, reviewer[:200],
                        rationale[:2000], time.time()))
        return pair_id

    def review_pair(self, pair_id: str, decision: str) -> None:
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        with self._connect() as db:
            cursor = db.execute("UPDATE preference_pairs SET status=? WHERE id=?",
                                ("approved" if decision == "approve" else "rejected", pair_id))
            if cursor.rowcount != 1:
                raise KeyError("preference pair not found")

    def export(self, output: str | Path, *, kind: str = "sft", approved_only: bool = True) -> int:
        if kind not in {"sft", "evaluation", "dpo"}:
            raise ValueError("kind must be sft, evaluation or dpo")
        if kind == "dpo":
            with self._connect() as db:
                rows = db.execute("""SELECT p.id, p.rationale, chosen.question AS prompt,
                    chosen.output_json AS chosen, rejected.output_json AS rejected
                    FROM preference_pairs p
                    JOIN trajectory_examples chosen ON chosen.id=p.chosen_id
                    JOIN trajectory_examples rejected ON rejected.id=p.rejected_id
                    WHERE p.status='approved' ORDER BY p.created_at""").fetchall()
            target = Path(output)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("w", encoding="utf-8") as stream:
                for row in rows:
                    chosen = json.loads(row["chosen"]).get("answer", "")
                    rejected = json.loads(row["rejected"]).get("answer", "")
                    stream.write(json.dumps({"prompt": row["prompt"], "chosen": chosen,
                                             "rejected": rejected,
                                             "rationale": row["rationale"],
                                             "pair_id": row["id"]}, ensure_ascii=False) + "\n")
            return len(rows)
        query = "SELECT * FROM trajectory_examples"
        if approved_only:
            query += " WHERE status='approved' AND failure_category='completed'"
        query += " ORDER BY created_at"
        with self._connect() as db:
            rows = db.execute(query).fetchall()
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as stream:
            for row in rows:
                input_data = json.loads(row["input_json"])
                output_data = json.loads(row["output_json"])
                if kind == "sft":
                    item = {"messages": [
                        {"role": "user", "content": input_data.get("question", "")},
                        {"role": "assistant", "content": output_data.get("answer", "")},
                    ], "metadata": {"example_id": row["id"],
                                   "failure_category": row["failure_category"],
                                   "policy_version": row["policy_version"]}}
                else:
                    item = {"id": row["id"], "question": input_data.get("question", ""),
                            "reference_report": output_data.get("answer", ""),
                            "category": row["failure_category"],
                            "requires_gold_review": True}
                stream.write(json.dumps(item, ensure_ascii=False) + "\n")
        return len(rows)

    def record_experiment(self, name: str, policy_version: str, dataset_version: str,
                          metrics: dict[str, Any], status: str = "candidate") -> str:
        if status not in {"candidate", "promoted", "rejected"}:
            raise ValueError("invalid experiment status")
        experiment_id = uuid.uuid4().hex
        with self._connect() as db:
            db.execute("INSERT INTO evolution_experiments VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (experiment_id, name[:200], policy_version[:100], dataset_version[:100],
                        json.dumps(metrics, ensure_ascii=False), status, time.time()))
        return experiment_id
