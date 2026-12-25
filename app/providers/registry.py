from __future__ import annotations

from app.core.errors import UnsupportedModelError
from app.providers.base import BaseLLMProvider


class ProviderRegistry:
    """Resolves model identifiers to concrete LLM provider adapters.

    Keeping provider selection isolated here lets future phases layer in
    intelligent routing (cost/latency/quality), fallbacks, and circuit breakers
    without modifying API routes or individual adapters.
    """

    def __init__(self, providers: list[BaseLLMProvider] | None = None) -> None:
        self._providers: list[BaseLLMProvider] = []
        self._by_name: dict[str, BaseLLMProvider] = {}
        for provider in providers or []:
            self.register(provider)

    def register(self, provider: BaseLLMProvider) -> None:
        name = provider.metadata.name
        if name in self._by_name:
            self._providers = [p for p in self._providers if p.metadata.name != name]
        self._providers.append(provider)
        self._by_name[name] = provider

    def get_by_name(self, name: str) -> BaseLLMProvider | None:
        return self._by_name.get(name)

    def list_providers(self) -> list[str]:
        return list(self._by_name.keys())

    def resolve_for_model(self, model: str) -> BaseLLMProvider:
        for provider in self._providers:
            if provider.supports_model(model):
                return provider
        raise UnsupportedModelError(model)

    async def close_all(self) -> None:
        for provider in self._providers:
            await provider.close()
