"""ResearchPilot 的原子 checkpoint 和追加式 trace。"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from .models import AgentState, TraceEvent


class RunStore:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.checkpoint_path = self.directory / "checkpoint.json"
        self.trace_path = self.directory / "trace.jsonl"
        self._lock = threading.RLock()

    def save_checkpoint(self, state: AgentState) -> None:
        payload = json.dumps(state.to_dict(), ensure_ascii=False, indent=2)
        with self._lock:
            fd, temporary = tempfile.mkstemp(prefix="checkpoint-", suffix=".tmp",
                                             dir=self.directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.checkpoint_path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

    def load_checkpoint(self) -> AgentState:
        with self.checkpoint_path.open("r", encoding="utf-8") as stream:
            return AgentState.from_dict(json.load(stream))

    def append_trace(self, event: TraceEvent) -> None:
        with self._lock, self.trace_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"seq": event.seq, "event": event.event,
                                     "round": event.round, "task_id": event.task_id,
                                     "payload": event.payload}, ensure_ascii=False) + "\n")
            stream.flush()

    def write_json(self, name: str, payload: Any) -> Path:
        target = self.directory / name
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target
