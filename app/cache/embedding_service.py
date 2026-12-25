from __future__ import annotations

import logging
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmbeddingResult:
    vector: list[float]
    model: str
    version: str
    dimensions: int


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Exact cosine similarity in [-1.0, 1.0] for fallback/SQLite comparison."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def format_pgvector(vector: list[float]) -> str:
    """Format float vector as pgvector literal '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{v:.8f}" for v in vector) + "]"


class BaseEmbeddingProvider(ABC):
    """Common async contract for real embedding providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str: ...

    @property
    @abstractmethod
    def model_name(self) -> str: ...

    @property
    @abstractmethod
    def version(self) -> str: ...

    @property
    @abstractmethod
    def dimensions(self) -> int: ...

    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    async def embed(self, text: str) -> EmbeddingResult: ...

    @abstractmethod
    async def close(self) -> None: ...


class GeminiEmbeddingProvider(BaseEmbeddingProvider):
    """Real Google Gemini embeddings using the existing GEMINI_API_KEY."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.gemini_api_key.strip()
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._model = settings.embedding_model.strip() or "gemini-embedding-001"
        self._dimensions = settings.embedding_dimensions
        self._timeout = httpx.Timeout(min(settings.request_timeout_seconds, 15.0))
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=self._timeout)

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def version(self) -> str:
        return "v1"

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def is_configured(self) -> bool:
        return bool(self._api_key)

    async def embed(self, text: str) -> EmbeddingResult:
        if not self._api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured for embeddings.")
        url = f"{self._base_url}/models/{self._model}:embedContent"
        response = await self._client.post(
            url,
            headers={
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
            },
            json={
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": self._dimensions,
                "taskType": "SEMANTIC_SIMILARITY",
            },
            timeout=self._timeout,
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"Gemini embedding request failed with HTTP {response.status_code}."
            )
        data = response.json()
        values = (data.get("embedding") or {}).get("values")
        if not isinstance(values, list) or not values:
            raise RuntimeError("Gemini embedding response did not contain vector values.")
        vec = [float(v) for v in values]
        return EmbeddingResult(
            vector=vec,
            model=self._model,
            version=self.version,
            dimensions=len(vec),
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class OpenAIEmbeddingProvider(BaseEmbeddingProvider):
    """Real OpenAI embeddings using the existing OPENAI_API_KEY."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.openai_api_key.strip()
        self._base_url = settings.openai_base_url.rstrip("/")
        self._model = settings.embedding_model.strip() or "text-embedding-3-small"
        self._dimensions = settings.embedding_dimensions
        self._timeout = httpx.Timeout(min(settings.request_timeout_seconds, 15.0))
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=self._timeout)

    @property
    def provider_name(self) -> str:
        return "openai"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def version(self) -> str:
        return "v1"

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def is_configured(self) -> bool:
        return bool(self._api_key)

    async def embed(self, text: str) -> EmbeddingResult:
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured for embeddings.")
        url = f"{self._base_url}/embeddings"
        response = await self._client.post(
            url,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self._model,
                "input": text,
                "dimensions": self._dimensions,
            },
            timeout=self._timeout,
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"OpenAI embedding request failed with HTTP {response.status_code}."
            )
        data = response.json()
        items = data.get("data") or []
        if not items or not isinstance(items[0].get("embedding"), list):
            raise RuntimeError("OpenAI embedding response did not contain vector values.")
        vec = [float(v) for v in items[0]["embedding"]]
        return EmbeddingResult(
            vector=vec,
            model=self._model,
            version=self.version,
            dimensions=len(vec),
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


def build_embedding_provider(settings: Settings) -> BaseEmbeddingProvider:
    if settings.embedding_provider == "openai":
        return OpenAIEmbeddingProvider(settings)
    return GeminiEmbeddingProvider(settings)
