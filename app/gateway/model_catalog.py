from __future__ import annotations

import math
from dataclasses import dataclass

from app.core.config import Settings
from app.schemas.chat import ChatCompletionRequest


@dataclass(frozen=True)
class ModelSpec:
    """Metadata describing a model registered in the central routing catalog."""

    provider: str
    model: str
    input_price_per_1m: float
    output_price_per_1m: float
    estimated_latency_ms: float
    quality_score: float
    max_context_tokens: int
    supports_streaming: bool = True
    supports_tools: bool = True

    def estimate_cost(
        self,
        input_tokens: int,
        expected_output_tokens: int,
    ) -> float:
        """Estimate total request cost in USD for the given token counts."""
        return (
            (input_tokens * self.input_price_per_1m)
            + (expected_output_tokens * self.output_price_per_1m)
        ) / 1_000_000.0


def estimate_input_tokens(request: ChatCompletionRequest) -> int:
    """Lightweight deterministic heuristic (~4 chars/token) for routing decisions."""
    chars = 0
    for message in request.messages:
        chars += len(message.content or "")
        for tc in message.tool_calls or []:
            chars += len(tc.function.name) + len(tc.function.arguments)
        chars += 12  # role / message framing overhead
    for tool in request.tools or []:
        chars += len(tool.function.name) + len(tool.function.description or "")
        if tool.function.parameters:
            chars += len(str(tool.function.parameters))
    return max(1, math.ceil(chars / 4))


def estimate_output_tokens(request: ChatCompletionRequest) -> int:
    """Conservative output token estimate for cost-based routing."""
    if request.max_tokens is not None:
        return min(request.max_tokens, 2048)
    return 512


class ModelCatalog:
    """Central catalog of known models, pricing/latency benchmarks, and EWMA latency."""

    def __init__(self, models: list[ModelSpec] | None = None) -> None:
        self._models: list[ModelSpec] = []
        self._by_key: dict[tuple[str, str], ModelSpec] = {}
        self._latency_ewma_ms: dict[tuple[str, str], float] = {}
        for spec in models or []:
            self.register(spec)

    @classmethod
    def from_settings(cls, settings: Settings) -> "ModelCatalog":
        """Build default model catalog from runtime configuration.

        Pricing/latency/quality values are configurable benchmark defaults used
        until automated evaluations and live telemetry supersede them.
        No Groq model name is hardcoded; it is included only when GROQ_MODEL is set.
        """
        specs: list[ModelSpec] = []

        openai_model = settings.openai_model.strip()
        if openai_model:
            specs.append(
                ModelSpec(
                    provider="openai",
                    model=openai_model,
                    input_price_per_1m=0.15,
                    output_price_per_1m=0.60,
                    estimated_latency_ms=650.0,
                    quality_score=84.0,
                    max_context_tokens=128_000,
                    supports_streaming=True,
                    supports_tools=True,
                )
            )
        if openai_model != "gpt-4o":
            specs.append(
                ModelSpec(
                    provider="openai",
                    model="gpt-4o",
                    input_price_per_1m=2.50,
                    output_price_per_1m=10.00,
                    estimated_latency_ms=900.0,
                    quality_score=94.0,
                    max_context_tokens=128_000,
                    supports_streaming=True,
                    supports_tools=True,
                )
            )

        gemini_model = settings.gemini_model.strip()
        if gemini_model:
            specs.append(
                ModelSpec(
                    provider="gemini",
                    model=gemini_model,
                    input_price_per_1m=0.10,
                    output_price_per_1m=0.40,
                    estimated_latency_ms=520.0,
                    quality_score=86.0,
                    max_context_tokens=1_000_000,
                    supports_streaming=True,
                    supports_tools=True,
                )
            )

        if settings.groq_configured:
            specs.append(
                ModelSpec(
                    provider="groq",
                    model=settings.groq_model.strip(),
                    input_price_per_1m=0.15,
                    output_price_per_1m=0.60,
                    estimated_latency_ms=340.0,
                    quality_score=88.0,
                    max_context_tokens=131_072,
                    supports_streaming=True,
                    supports_tools=True,
                )
            )

        return cls(models=specs)

    def register(self, spec: ModelSpec) -> None:
        key = (spec.provider, spec.model)
        if key in self._by_key:
            self._models = [m for m in self._models if (m.provider, m.model) != key]
        self._models.append(spec)
        self._by_key[key] = spec

    def list_models(self) -> list[ModelSpec]:
        return list(self._models)

    def get_model(self, provider: str, model: str) -> ModelSpec | None:
        return self._by_key.get((provider, model))

    def record_latency(self, provider: str, model: str, latency_ms: float) -> None:
        """Update EWMA measured latency for (provider, model)."""
        if latency_ms <= 0:
            return
        key = (provider, model)
        previous = self._latency_ewma_ms.get(key)
        alpha = 0.3
        self._latency_ewma_ms[key] = (
            latency_ms if previous is None else (alpha * latency_ms + (1.0 - alpha) * previous)
        )

    def get_effective_latency_ms(self, spec: ModelSpec) -> float:
        """Return measured historical latency if available, else benchmark estimate."""
        return self._latency_ewma_ms.get((spec.provider, spec.model), spec.estimated_latency_ms)

    def get_measured_latency_ms(self, spec: ModelSpec) -> float | None:
        return self._latency_ewma_ms.get((spec.provider, spec.model))
