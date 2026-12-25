from __future__ import annotations

import asyncio

from app.core.errors import ChaosFailureError, ProviderError
from app.gateway.circuit_breaker import (
    CircuitBreaker,
    CircuitState,
    InMemoryCircuitBreakerBackend,
)


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


async def test_circuit_breaker_full_state_lifecycle() -> None:
    clock = FakeClock()
    backend = InMemoryCircuitBreakerBackend(time_fn=clock)
    cb = CircuitBreaker(
        backend=backend,
        failure_threshold=2,
        recovery_timeout=30.0,
        half_open_requests=1,
    )

    # CLOSED allows requests
    allowed, is_probe = await cb.allow_request("gemini")
    assert allowed is True and is_probe is False

    # 1st failure stays CLOSED
    await cb.record_failure("gemini", ProviderError("err", provider="gemini", status_code=503))
    assert (await cb.get_status("gemini")).state == CircuitState.CLOSED

    # 2nd failure opens circuit
    await cb.record_failure("gemini", ProviderError("err", provider="gemini", status_code=503))
    assert (await cb.get_status("gemini")).state == CircuitState.OPEN
    allowed, _ = await cb.allow_request("gemini")
    assert allowed is False

    # After recovery timeout -> HALF_OPEN allows limited probes
    clock.now += 31.0
    allowed1, probe1 = await cb.allow_request("gemini")
    allowed2, _probe2 = await cb.allow_request("gemini")
    assert allowed1 is True and probe1 is True
    assert allowed2 is False
    assert (await cb.get_status("gemini")).state == CircuitState.HALF_OPEN

    # Probe failure reopens circuit
    await cb.record_failure("gemini", ProviderError("still bad", provider="gemini", status_code=503))
    assert (await cb.get_status("gemini")).state == CircuitState.OPEN

    # After another recovery timeout, probe success closes circuit
    clock.now += 31.0
    allowed3, probe3 = await cb.allow_request("gemini")
    assert allowed3 is True and probe3 is True
    await cb.record_success("gemini")
    snap = await cb.get_status("gemini")
    assert snap.state == CircuitState.CLOSED
    assert snap.consecutive_failures == 0


async def test_circuit_breaker_concurrent_half_open_probes() -> None:
    clock = FakeClock()
    backend = InMemoryCircuitBreakerBackend(time_fn=clock)
    cb = CircuitBreaker(
        backend=backend,
        failure_threshold=1,
        recovery_timeout=10.0,
        half_open_requests=2,
    )

    await cb.record_failure("groq", ProviderError("boom", provider="groq", status_code=503))
    clock.now += 11.0

    results = await asyncio.gather(*(cb.allow_request("groq") for _ in range(10)))
    allowed_count = sum(1 for allowed, _probe in results if allowed)
    assert allowed_count == 2


async def test_circuit_breaker_ignores_client_and_chaos_errors() -> None:
    cb = CircuitBreaker(backend=InMemoryCircuitBreakerBackend(), failure_threshold=1)

    await cb.record_failure("gemini", ChaosFailureError("gemini"))
    await cb.record_failure(
        "gemini",
        ProviderError("bad req", provider="gemini", status_code=400, code="invalid_request_error"),
    )
    snap = await cb.get_status("gemini")
    assert snap.state == CircuitState.CLOSED
    assert snap.consecutive_failures == 0
