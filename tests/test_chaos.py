from __future__ import annotations

import pytest

from app.core.errors import ChaosFailureError
from app.database.models import Team
from app.gateway.chaos import parse_chaos_header
from app.gateway.circuit_breaker import CircuitState
from app.schemas.chat import ChatCompletionRequest, ChatMessage
from tests.test_retry_fallback import ScriptedProvider, _build_orchestrator


def test_chaos_header_parsing_and_gating() -> None:
    disabled = parse_chaos_header("fail-provider=gemini", chaos_enabled=False)
    assert disabled.active is False

    enabled = parse_chaos_header("fail-provider=Gemini", chaos_enabled=True)
    assert enabled.active is True
    assert enabled.should_fail("gemini") is True
    assert enabled.should_fail("groq") is False

    unknown = parse_chaos_header("fail-provider=nonexistent", chaos_enabled=True)
    assert unknown.active is True
    assert unknown.should_fail("gemini") is False


async def test_chaos_forces_fallback_without_calling_target_or_opening_circuit() -> None:
    gemini = ScriptedProvider("gemini", "gemini-3.5-flash-lite", ["never-called"])
    groq = ScriptedProvider("groq", "groq-model", ["fallback-ok"])
    orch, cb = _build_orchestrator(gemini, groq, max_retries=1, chaos_enabled=True)
    team = Team(name="T", slug="t", status="active")
    req = ChatCompletionRequest(model="auto", messages=[ChatMessage(role="user", content="Hi")])

    response, trace = await orch.complete(
        req,
        team=team,
        chaos_header="fail-provider=gemini",
    )
    assert response.choices[0].message.content == "fallback-ok"
    assert gemini.calls == 0  # Target provider was never contacted!
    assert groq.calls == 1
    assert trace.fallback_used is True
    assert trace.chaos_triggered is True
    assert trace.selected_provider == "groq"

    # Circuit breaker MUST NOT count intentional chaos failure as provider outage.
    snap = await cb.get_status("gemini")
    assert snap.state == CircuitState.CLOSED
    assert snap.consecutive_failures == 0


async def test_chaos_disabled_ignores_header() -> None:
    gemini = ScriptedProvider("gemini", "gemini-3.5-flash-lite", ["real-gemini"])
    groq = ScriptedProvider("groq", "groq-model", ["groq-unused"])
    orch, _cb = _build_orchestrator(gemini, groq, max_retries=1, chaos_enabled=False)
    team = Team(name="T", slug="t", status="active")
    req = ChatCompletionRequest(model="auto", messages=[ChatMessage(role="user", content="Hi")])

    response, trace = await orch.complete(
        req,
        team=team,
        chaos_header="fail-provider=gemini",
    )
    assert response.choices[0].message.content == "real-gemini"
    assert trace.chaos_triggered is False
    assert trace.fallback_used is False
    assert gemini.calls == 1
    assert groq.calls == 0


async def test_chaos_all_providers_fail() -> None:
    gemini = ScriptedProvider("gemini", "gemini-3.5-flash-lite", ["never"])
    groq = ScriptedProvider("groq", "groq-model", ["never"])
    # Custom orchestrator with chaos on gemini and real failure on groq
    groq._effects = [ChaosFailureError("groq")]
    orch, _cb = _build_orchestrator(gemini, groq, max_retries=0, chaos_enabled=True)
    team = Team(name="T", slug="t", status="active")
    req = ChatCompletionRequest(model="auto", messages=[ChatMessage(role="user", content="Hi")])

    with pytest.raises(Exception) as exc_info:
        await orch.complete(req, team=team, chaos_header="fail-provider=gemini")
    assert "gemini" in str(exc_info.value)
    assert "groq" in str(exc_info.value)
