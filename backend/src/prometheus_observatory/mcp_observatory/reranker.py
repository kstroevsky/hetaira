"""Optional LOCAL_ONLY cross-encoder reranker client (bge-reranker-v2-m3 / RuModernBERT).

Strictly loopback-only (http://127.0.0.1 or http://[::1], follow_redirects=False,
trust_env=False). Supports standard local serving endpoints:
- vLLM / llama.cpp / Infinity / Cohere-compatible: POST /v1/rerank or /rerank
  returning {"results": [{"index": 0, "relevance_score": 0.91}, ...]}
- HuggingFace Text Embeddings Inference (TEI): POST /rerank
  returning [{"index": 0, "score": 0.91}, ...]
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

DEFAULT_LOCAL_RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"
DEFAULT_LOCAL_RERANKER_REVISION = "local"


def _validate_loopback_reranker_url(base_url: str) -> str:
    parsed = urlparse((base_url or "").strip())
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}:
        raise ValueError(
            "Local reranker URL must use http and literal loopback 127.0.0.1 or [::1]"
        )
    if parsed.username or parsed.password:
        raise ValueError("Credentials are not permitted in local reranker URLs")
    clean = base_url.strip().rstrip("/")
    path_lower = (parsed.path or "").rstrip("/").lower()
    if path_lower.endswith("/rerank"):
        return clean
    if path_lower.endswith("/v1"):
        return f"{clean}/rerank"
    return f"{clean}/rerank"


def _normalize_logit_or_prob(val: float) -> float:
    if not math.isfinite(val):
        raise ValueError("Local reranker returned non-finite relevance score")
    return val


@dataclass(slots=True)
class LocalLoopbackRerankerClient:
    """Strictly LOCAL_ONLY loopback HTTP cross-encoder reranker (LocalCrossEncoderReranker)."""

    base_url: str
    model: str = DEFAULT_LOCAL_RERANKER_MODEL
    model_revision: str = DEFAULT_LOCAL_RERANKER_REVISION
    timeout_seconds: float = 60.0
    _endpoint_url: str = ""

    def __post_init__(self) -> None:
        if not self.model or not self.model.strip():
            raise ValueError("Local reranker model name must be non-empty")
        if not self.model_revision or not self.model_revision.strip():
            raise ValueError("Local reranker model_revision must be non-empty")
        self._endpoint_url = _validate_loopback_reranker_url(self.base_url)

    def rerank(self, query: str, candidates: list[str]) -> list[float]:
        """Score candidate texts jointly against query via local loopback cross-encoder."""
        if not candidates:
            return []
        payload = {
            "model": self.model,
            "query": query,
            "documents": list(candidates),
            "texts": list(candidates),  # TEI /rerank compatibility alias
            "return_documents": False,
        }
        with httpx.Client(
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = client.post(
                self._endpoint_url,
                headers={"Content-Type": "application/json"},
                json=payload,
            )
            if response.is_redirect:
                raise PermissionError("Local reranker endpoint redirects are forbidden")
            response.raise_for_status()
            body = response.json()

        raw_scores = self._parse_scores(body, len(candidates))
        if any(s < 0.0 or s > 1.0 for s in raw_scores):
            return [1.0 / (1.0 + math.exp(-max(-40.0, min(40.0, s)))) for s in raw_scores]
        return raw_scores

    def _parse_scores(self, body: Any, expected_count: int) -> list[float]:
        if isinstance(body, dict):
            rows = body.get("results")
            if rows is None:
                rows = body.get("data")
        elif isinstance(body, list):
            rows = body
        else:
            rows = None

        if not isinstance(rows, list) or len(rows) != expected_count:
            raise ValueError("Local reranker response count mismatch")

        ordered: list[float | None] = [None] * expected_count
        for pos, item in enumerate(rows):
            if not isinstance(item, dict):
                raise ValueError("Local reranker response item must be a JSON object")
            idx = item.get("index", pos)
            if not isinstance(idx, int) or idx < 0 or idx >= expected_count:
                raise ValueError(f"Local reranker returned invalid index {idx!r}")
            raw_val = item.get("relevance_score")
            if raw_val is None:
                raw_val = item.get("score")
            if not isinstance(raw_val, int | float) or isinstance(raw_val, bool):
                raise ValueError("Local reranker response item missing numeric score")
            ordered[idx] = _normalize_logit_or_prob(float(raw_val))

        if any(v is None for v in ordered):
            raise ValueError("Local reranker response omitted one or more candidate indices")
        return [float(v) for v in ordered if v is not None]
