from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import time
import tracemalloc
import uuid
from collections.abc import AsyncIterator

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.config import Settings, get_settings
from app.database.models import Team
from app.main import create_app
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.schemas.chat import (
    ChatCompletionChunk,
    ChatCompletionChunkChoice,
    ChatCompletionDelta,
    ChatCompletionRequest,
    ChatCompletionResponse,
    UsageInfo,
)


class MockStreamingProvider(BaseLLMProvider):
    """Deterministic mock provider for measuring pure gateway overhead."""

    def __init__(self, *, name: str = "gemini", model: str = "gemini-3.5-flash-lite", delay_ms: float = 0.0) -> None:
        self._name = name
        self._model = model
        self._delay_s = delay_ms / 1000.0

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(
            name=self._name,
            default_model=self._model,
        )

    def supports_model(self, model: str) -> bool:
        return model.strip().lower() == self._model.lower()

    def is_configured(self) -> bool:
        return True

    async def close(self) -> None:
        return None

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        raise NotImplementedError("Streaming benchmark only.")

    async def stream_chat_completion(
        self,
        request: ChatCompletionRequest,
    ) -> AsyncIterator[ChatCompletionChunk]:
        async def _gen() -> AsyncIterator[ChatCompletionChunk]:
            tokens = ["Hello", " ", "from", " ", "Tomato", " ", "benchmark", "."]
            per_chunk = self._delay_s / len(tokens) if self._delay_s > 0 else 0.0
            for idx, tok in enumerate(tokens):
                if per_chunk > 0:
                    await asyncio.sleep(per_chunk)
                is_last = idx == len(tokens) - 1
                yield ChatCompletionChunk(
                    id=f"chatcmpl-bench-{idx}",
                    created=1730000000,
                    model=self._model,
                    choices=[
                        ChatCompletionChunkChoice(
                            index=0,
                            delta=ChatCompletionDelta(role="assistant" if idx == 0 else None, content=tok),
                            finish_reason="stop" if is_last else None,
                        )
                    ],
                    usage=UsageInfo(prompt_tokens=8, completion_tokens=len(tokens), total_tokens=8 + len(tokens))
                    if is_last
                    else None,
                )

        return _gen()


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[rank], 2)


async def run_benchmark(*, concurrency: int, provider_delay_ms: float, pool_size: int, max_overflow: int) -> dict[str, object]:
    base = get_settings()
    settings = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        DEBUG=False,
        LOG_LEVEL="WARNING",
        DATABASE_URL=base.database_url,
        DB_POOL_SIZE=pool_size,
        DB_MAX_OVERFLOW=max_overflow,
        REDIS_URL=base.redis_url,
        API_KEY_PEPPER=base.api_key_pepper or "bench-pepper",
        DEFAULT_API_KEY_RPM_LIMIT=10_000,
        SEMANTIC_CACHE_ENABLED=False,
        TRACE_STREAM_ENABLED=True,
        TRACE_WORKER_EMBEDDED=False,
        EVAL_API_ENABLED=False,
    )
    registry = ProviderRegistry(providers=[MockStreamingProvider(delay_ms=provider_delay_ms)])
    app = create_app(settings=settings, provider_registry=registry)

    team_id: uuid.UUID | None = None
    tracemalloc.start()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://benchmark") as client:
            slug = f"bench-{uuid.uuid4().hex[:8]}"
            team_resp = await client.post("/internal/teams", json={"name": f"Bench {slug}", "slug": slug})
            team_resp.raise_for_status()
            team = team_resp.json()
            team_id = uuid.UUID(team["id"])

            key_resp = await client.post(
                f"/internal/teams/{team['id']}/api-keys",
                json={"name": "bench-key"},
            )
            key_resp.raise_for_status()
            raw_key = key_resp.json()["api_key"]
            headers = {"Authorization": f"Bearer {raw_key}"}
            payload = {
                "model": "auto",
                "messages": [{"role": "user", "content": "Run streaming benchmark"}],
                "stream": True,
                "max_tokens": 32,
            }

            # Warmup request (populates SQLAlchemy statement cache & Redis pool)
            async with client.stream("POST", "/v1/chat/completions", headers=headers, json=payload) as warm:
                assert warm.status_code == 200
                async for _ in warm.aiter_lines():
                    pass

            latencies_ms: list[float] = []
            overheads_ms: list[float] = []
            success = 0
            failed = 0

            async def _one() -> None:
                nonlocal success, failed
                t0 = time.perf_counter()
                saw_done = False
                try:
                    async with client.stream("POST", "/v1/chat/completions", headers=headers, json=payload) as resp:
                        if resp.status_code != 200:
                            failed += 1
                            return
                        async for line in resp.aiter_lines():
                            if line.strip() == "data: [DONE]":
                                saw_done = True
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    if saw_done:
                        success += 1
                        latencies_ms.append(elapsed)
                        overheads_ms.append(max(0.0, elapsed - provider_delay_ms))
                    else:
                        failed += 1
                except Exception:
                    failed += 1

            wall_t0 = time.perf_counter()
            await asyncio.gather(*(_one() for _ in range(concurrency)))
            wall_ms = (time.perf_counter() - wall_t0) * 1000.0

            _, peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()

        # Cleanup benchmark team (cascades keys/usage/records)
        if team_id is not None:
            async with app.state.db_manager.session_factory() as session:
                await session.execute(delete(Team).where(Team.id == team_id))
                await session.commit()

    return {
        "mode": "controlled_mock_provider",
        "backend": settings.database_url.split("://", 1)[0],
        "pool": f"{pool_size}/{max_overflow}",
        "concurrency": concurrency,
        "provider_delay_ms": provider_delay_ms,
        "success": success,
        "failed": failed,
        "streaming_completion_rate_pct": round((success / concurrency) * 100.0, 2),
        "wall_time_ms": round(wall_ms, 2),
        "throughput_rps": round((concurrency / (wall_ms / 1000.0)), 2) if wall_ms > 0 else 0.0,
        "total_latency_ms": {
            "p50": _percentile(latencies_ms, 50),
            "p95": _percentile(latencies_ms, 95),
            "p99": _percentile(latencies_ms, 99),
            "avg": round(statistics.mean(latencies_ms), 2) if latencies_ms else 0.0,
        },
        "gateway_overhead_ms": {
            "p50": _percentile(overheads_ms, 50),
            "p95": _percentile(overheads_ms, 95),
            "p99": _percentile(overheads_ms, 99),
            "avg": round(statistics.mean(overheads_ms), 2) if overheads_ms else 0.0,
        },
        "peak_python_heap_mb": round(peak_bytes / (1024 * 1024), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--provider-delay-ms", type=float, default=0.0)
    parser.add_argument("--pool-size", type=int, default=20)
    parser.add_argument("--max-overflow", type=int, default=30)
    args = parser.parse_args()
    result = asyncio.run(
        run_benchmark(
            concurrency=args.concurrency,
            provider_delay_ms=args.provider_delay_ms,
            pool_size=args.pool_size,
            max_overflow=args.max_overflow,
        )
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
