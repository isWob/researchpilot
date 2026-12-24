"""带边界检查的 OpenAI Chat Completions 兼容客户端。"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ChatClient:
    def __init__(self, base_url: str, api_key: str, model: str, *,
                 timeout: int = 90, retries: int = 2,
                 max_response_bytes: int = 5_000_000) -> None:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("模型 BASE_URL 必须是有效 HTTP(S) 地址")
        if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("远程模型接口必须使用 HTTPS")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("模型 BASE_URL 不得包含凭据、查询参数或片段")
        if not api_key.strip() or not model.strip():
            raise ValueError("模型 API Key 和模型名称不能为空")
        self.url = base_url.rstrip("/")
        if not self.url.endswith("/chat/completions"):
            self.url += "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout = max(5, min(timeout, 180))
        self.retries = max(0, min(retries, 3))
        self.max_response_bytes = max_response_bytes

    @classmethod
    def from_env(cls) -> ChatClient:
        return cls(os.getenv("RESEARCHPILOT_BASE_URL", ""),
                   os.getenv("RESEARCHPILOT_API_KEY", ""),
                   os.getenv("RESEARCHPILOT_MODEL", ""),
                   timeout=int(os.getenv("RESEARCHPILOT_TIMEOUT", "90")))

    def complete(self, messages: list[dict[str, Any]], *,
                 tools: list[dict[str, Any]] | None = None,
                 temperature: float = 0.1) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": self.model, "messages": messages,
                                   "temperature": temperature, "stream": False}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.url, data=body,
            headers={"Authorization": "Bearer " + self.api_key,
                     "Content-Type": "application/json"}, method="POST")
        opener = urllib.request.build_opener(_NoRedirect())
        for attempt in range(self.retries + 1):
            try:
                with opener.open(request, timeout=self.timeout) as response:
                    raw = response.read(self.max_response_bytes + 1)
                if len(raw) > self.max_response_bytes:
                    raise RuntimeError("模型响应超过大小限制")
                data = json.loads(raw.decode("utf-8"))
                choices = data.get("choices") or []
                if not choices or not isinstance(choices[0].get("message"), dict):
                    raise RuntimeError("模型接口没有返回 assistant 消息")
                return {"message": choices[0]["message"],
                        "finish_reason": choices[0].get("finish_reason"),
                        "usage": data.get("usage") if isinstance(data.get("usage"), dict) else {}}
            except urllib.error.HTTPError as exc:
                retryable = exc.code in {408, 409, 425, 429, 500, 502, 503, 504}
                if not retryable or attempt >= self.retries:
                    raise RuntimeError(f"模型接口返回 HTTP {exc.code}") from None
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt >= self.retries:
                    raise RuntimeError(f"模型接口请求失败：{type(exc).__name__}") from None
            if attempt < self.retries:
                time.sleep(min(0.5 * (2 ** attempt), 2.0))
        raise RuntimeError("模型接口请求失败")


class TavilySearch:
    """Tavily 搜索适配器，只返回有界且可引用的网页片段。"""

    endpoint = "https://api.tavily.com/search"

    def __init__(self, api_key: str, *, timeout: int = 25,
                 max_results: int = 5, max_excerpt_chars: int = 3000) -> None:
        if not api_key.strip():
            raise ValueError("TAVILY_API_KEY 不能为空")
        self.api_key = api_key
        self.timeout = max(5, min(timeout, 60))
        self.max_results = max(1, min(max_results, 8))
        self.max_excerpt_chars = max(500, min(max_excerpt_chars, 5000))

    @classmethod
    def from_env(cls) -> TavilySearch:
        return cls(os.getenv("TAVILY_API_KEY", ""))

    def search(self, query: str) -> list[dict[str, Any]]:
        query = " ".join(query.split())[:500]
        if not query:
            raise ValueError("搜索 query 不能为空")
        body = json.dumps({"api_key": self.api_key, "query": query,
                           "max_results": self.max_results,
                           "include_answer": False,
                           "include_raw_content": False,
                           "search_depth": "basic"}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.endpoint, data=body,
                                         headers={"Content-Type": "application/json"},
                                         method="POST")
        try:
            opener = urllib.request.build_opener(_NoRedirect())
            with opener.open(request, timeout=self.timeout) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise RuntimeError("搜索服务响应超过大小限制")
            data = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"搜索服务返回 HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(f"搜索服务请求失败：{type(exc).__name__}") from None
        results = []
        for item in data.get("results", [])[:self.max_results]:
            url = item.get("url")
            title = item.get("title")
            content = item.get("content") or item.get("raw_content") or ""
            if not isinstance(url, str) or not url.startswith(("https://", "http://")):
                continue
            results.append({"title": str(title or url)[:300], "url": url[:2000],
                            "content": " ".join(str(content).split())[:self.max_excerpt_chars],
                            "score": float(item.get("score", 0.0) or 0.0)})
        return results
