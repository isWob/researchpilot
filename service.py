"""带 Bearer 鉴权和并发上限的 ResearchPilot HTTP API。"""
from __future__ import annotations

import hmac
import os
import threading
import uuid
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Header, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from .live_agents import LiveResearchTeam
from .provider import ChatClient, TavilySearch

app = FastAPI(title="ResearchPilot", version="1.0.0")
MAX_CONCURRENT = max(1, min(int(os.getenv("RESEARCHPILOT_MAX_CONCURRENT_RUNS", "2")), 16))
RUNS_DIR = Path(os.getenv("RESEARCHPILOT_RUNS_DIR", "projects/researchpilot/artifacts/service-runs"))
_slots = threading.BoundedSemaphore(MAX_CONCURRENT)
bearer_scheme = HTTPBearer(auto_error=False)


class ResearchRequest(BaseModel):
    question: str = Field(min_length=1, max_length=6000)


def _authorize(authorization: str | None) -> None:
    expected = os.getenv("RESEARCHPILOT_SERVICE_API_KEY", "")
    if len(expected) < 24:
        raise HTTPException(status_code=503, detail="service authentication is not configured")
    token = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="unauthorized")


@app.middleware("http")
async def request_id(request: Request, call_next):
    rid = request.headers.get("x-request-id", "")
    if not rid or len(rid) > 80 or not rid.replace("-", "").replace("_", "").isalnum():
        rid = uuid.uuid4().hex
    response = await call_next(request)
    response.headers["x-request-id"] = rid
    return response


@app.get("/health")
def health() -> dict[str, object]:
    required = ["RESEARCHPILOT_BASE_URL", "RESEARCHPILOT_API_KEY",
                "RESEARCHPILOT_MODEL", "TAVILY_API_KEY"]
    return {"status": "ok", "live_configured": all(os.getenv(k) for k in required),
            "max_concurrent_runs": MAX_CONCURRENT}


@app.post("/v1/research")
def research(payload: ResearchRequest,
             credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme)) -> dict[str, object]:
    _authorize(f"Bearer {credentials.credentials}" if credentials else None)
    remote_allowed = os.getenv("RESEARCHPILOT_ALLOW_REMOTE_DATA_UPLOAD", "false").lower() == "true"
    host = urlparse(os.getenv("RESEARCHPILOT_BASE_URL", "")).hostname
    if host not in {"localhost", "127.0.0.1", "::1"} and not remote_allowed:
        raise HTTPException(status_code=503, detail="remote model data transfer is disabled")
    try:
        model_client = ChatClient.from_env()
        search_client = TavilySearch.from_env()
    except ValueError:
        raise HTTPException(status_code=503, detail="model or search provider configuration is invalid") from None
    if not _slots.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="research capacity is full")
    try:
        run_id = uuid.uuid4().hex[:16]
        output = RUNS_DIR / run_id
        max_model_calls = max(5, min(int(os.getenv("RESEARCHPILOT_MAX_MODEL_CALLS", "48")), 100))
        team = LiveResearchTeam(model_client, search_client, output,
                                max_model_calls=max_model_calls)
        result = team.run(payload.question)
        if result["status"] != "completed":
            raise HTTPException(status_code=502, detail="research run failed; inspect private run artifacts")
        return {"run_id": run_id, "answer": result["answer"],
                "evidence": result["evidence"], "agents": result["agents"],
                "report_readiness": result.get("report_readiness"),
                "usage": result["usage"], "model_calls": result["model_calls"],
                "search_calls": result["search_calls"]}
    finally:
        _slots.release()
