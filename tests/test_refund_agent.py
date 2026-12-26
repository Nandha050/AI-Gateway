from __future__ import annotations

import ast
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.core.config import Settings
from app.database.connection import DatabaseManager
from app.main import create_app
from app.observability.trace_event import TraceEvent
from app.observability.trace_publisher import TracePublisher
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.refund_agent.agent import RefundResolutionAgent
from app.refund_agent.gateway_client import TomatoGatewayClient
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    ToolCall,
    ToolCallFunction,
    UsageInfo,
)
from scripts.seed_orders import seed_orders


class RecordingTracePublisher(TracePublisher):
    """Captures emitted TraceEvents in-memory for assertions."""

    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def publish(self, event: TraceEvent) -> bool:
        self.events.append(event)
        return True


class ScriptedRefundProvider(BaseLLMProvider):
    """Mock provider plugged into the REAL Tomato Gateway for end-to-end tests."""

    def __init__(self) -> None:
        self.calls: list[ChatCompletionRequest] = []

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name="gemini", default_model="gemini-2.5-flash")

    def supports_model(self, model: str) -> bool:
        return model.startswith("gemini-")

    def is_configured(self) -> bool:
        return True

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.calls.append(request)
        tool_msgs = [m for m in request.messages if m.role == "tool"]
        step = len(tool_msgs)
        if step == 0:
            tc = ToolCall(
                id="call_get_1",
                function=ToolCallFunction(name="get_order", arguments=json.dumps({"order_id": "ORD101"})),
            )
            return self._tc_response(request.model, tc)
        if step == 1:
            tc = ToolCall(
                id="call_pol_2",
                function=ToolCallFunction(name="check_refund_policy", arguments=json.dumps({"order_id": "ORD101"})),
            )
            return self._tc_response(request.model, tc)
        if step == 2:
            tc = ToolCall(
                id="call_calc_3",
                function=ToolCallFunction(name="calculate_refund", arguments=json.dumps({"order_id": "ORD101"})),
            )
            return self._tc_response(request.model, tc)
        if step == 3:
            tc = ToolCall(
                id="call_proc_4",
                function=ToolCallFunction(
                    name="process_refund",
                    arguments=json.dumps({"order_id": "ORD101", "refund_amount": 1500}),
                ),
            )
            return self._tc_response(request.model, tc)
        return ChatCompletionResponse(
            id="chatcmpl-final",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(
                        role="assistant",
                        content="Your refund of ₹1,500 INR for order ORD101 has been processed successfully.",
                    ),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=120, completion_tokens=20, total_tokens=140),
        )

    @staticmethod
    def _tc_response(model: str, tc: ToolCall) -> ChatCompletionResponse:
        return ChatCompletionResponse(
            id=f"chatcmpl-{tc.id}",
            created=1700000000,
            model=model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(
                        role="assistant",
                        content=None,
                        tool_calls=[tc],
                    ),
                    finish_reason="tool_calls",
                )
            ],
            usage=UsageInfo(prompt_tokens=80, completion_tokens=15, total_tokens=95),
        )

    async def stream_chat_completion(
        self, request: ChatCompletionRequest
    ) -> AsyncIterator[ChatCompletionChunk]:
        raise NotImplementedError

    async def close(self) -> None:
        return None


def _mock_gateway_client(responses: list[dict[str, Any] | tuple[int, dict[str, Any]]]) -> tuple[TomatoGatewayClient, list[httpx.Request]]:
    requests_seen: list[httpx.Request] = []
    idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal idx
        requests_seen.append(request)
        assert request.url.path == "/v1/chat/completions"
        item = responses[min(idx, len(responses) - 1)]
        idx += 1
        if isinstance(item, tuple):
            status_code, body = item
            return httpx.Response(status_code, json=body)
        return httpx.Response(
            200,
            json=item,
            headers={
                "X-Tomato-Request-Id": f"req_mock_{idx}",
                "X-Tomato-Provider": "gemini",
                "X-Tomato-Model": "gemini-2.5-flash",
                "X-Tomato-Strategy": "cheapest",
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gw = TomatoGatewayClient(base_url="http://tomato-gw.local", http_client=http_client)
    return gw, requests_seen


def _tool_resp(name: str, args: dict[str, Any] | str, call_id: str) -> dict[str, Any]:
    arg_str = args if isinstance(args, str) else json.dumps(args)
    return {
        "id": f"chatcmpl-{call_id}",
        "model": "gemini-2.5-flash",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": arg_str},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
    }


def _text_resp(text: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-text",
        "model": "gemini-2.5-flash",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 60, "completion_tokens": 15, "total_tokens": 75},
    }


def test_refund_agent_has_zero_direct_provider_imports() -> None:
    forbidden = ("openai", "google", "groq", "anthropic", "app.providers")
    root = Path(__file__).resolve().parent.parent / "app" / "refund_agent"
    for py_file in root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for mod in forbidden:
                        assert not alias.name.startswith(mod), (
                            f"Forbidden import '{alias.name}' found in {py_file}"
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                for mod in forbidden:
                    assert not node.module.startswith(mod), (
                        f"Forbidden from-import '{node.module}' found in {py_file}"
                    )


@pytest.mark.asyncio
async def test_agent_full_eligible_refund_flow_via_gateway(db_manager: DatabaseManager) -> None:
    gw, seen = _mock_gateway_client(
        [
            _tool_resp("get_order", {"order_id": "ORD101"}, "c1"),
            _tool_resp("check_refund_policy", {"order_id": "ORD101"}, "c2"),
            _tool_resp("calculate_refund", {"order_id": "ORD101"}, "c3"),
            _tool_resp("process_refund", {"order_id": "ORD101", "refund_amount": 1500}, "c4"),
            _text_resp("Your refund of ₹1,500 has been processed successfully."),
        ]
    )
    agent = RefundResolutionAgent(gateway_client=gw)
    async with db_manager.session_factory() as session:
        await seed_orders(session)
        res = await agent.run(
            session=session,
            api_key="tai_test_key",
            user_message="I purchased order ORD101, arrived damaged. Refund please.",
            model="auto",
        )

    assert res.success is True
    assert res.order_id == "ORD101"
    assert res.refund_status == "refunded"
    assert float(res.refund_amount or 0) == 1500.0
    assert [t.tool_name for t in res.tool_calls] == [
        "get_order",
        "check_refund_policy",
        "calculate_refund",
        "process_refund",
    ]
    assert len(seen) == 5
    for req in seen:
        assert req.url.host == "tomato-gw.local"
        assert req.headers["authorization"] == "Bearer tai_test_key"
        assert json.loads(req.content)["model"] == "auto"
    assert len(res.gateway_rounds) == 5
    assert res.total_tokens == (60 * 4) + 75


@pytest.mark.asyncio
async def test_agent_missing_order_id_asks_customer(db_manager: DatabaseManager) -> None:
    gw, seen = _mock_gateway_client(
        [_text_resp("Could you please share your order ID so I can check refund eligibility?")]
    )
    agent = RefundResolutionAgent(gateway_client=gw)
    async with db_manager.session_factory() as session:
        await seed_orders(session)
        res = await agent.run(
            session=session,
            api_key="tai_test_key",
            user_message="My item broke, I want a refund.",
        )
    assert res.success is True
    assert res.order_id is None
    assert res.tool_calls == []
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_agent_unknown_order_and_rejected_order(db_manager: DatabaseManager) -> None:
    # Unknown order ORD999
    gw_unk, _ = _mock_gateway_client(
        [
            _tool_resp("get_order", {"order_id": "ORD999"}, "u1"),
            _text_resp("Order ORD999 could not be found."),
        ]
    )
    async with db_manager.session_factory() as session:
        await seed_orders(session)
        res_unk = await RefundResolutionAgent(gateway_client=gw_unk).run(
            session=session, api_key="tai_k", user_message="Refund ORD999"
        )
    assert res_unk.success is False
    assert res_unk.tool_calls[0].result["error"] == "ORDER_NOT_FOUND"

    # Ineligible order ORD102
    gw_rej, _ = _mock_gateway_client(
        [
            _tool_resp("get_order", {"order_id": "ORD102"}, "r1"),
            _tool_resp("check_refund_policy", {"order_id": "ORD102"}, "r2"),
            _text_resp("Order ORD102 is not eligible for return."),
        ]
    )
    async with db_manager.session_factory() as session:
        res_rej = await RefundResolutionAgent(gateway_client=gw_rej).run(
            session=session, api_key="tai_k", user_message="Refund ORD102"
        )
    assert res_rej.success is False
    assert res_rej.refund_status == "rejected"
    assert [t.tool_name for t in res_rej.tool_calls] == ["get_order", "check_refund_policy"]


@pytest.mark.asyncio
async def test_agent_enforces_prerequisites_and_truthfulness_and_max_iterations(
    db_manager: DatabaseManager,
) -> None:
    # 1. Skipping straight to process_refund must be blocked by prerequisite check
    gw_skip, _ = _mock_gateway_client(
        [
            _tool_resp("process_refund", {"order_id": "ORD101", "refund_amount": 1500}, "s1"),
            _text_resp("Your refund has been processed successfully."),
        ]
    )
    async with db_manager.session_factory() as session:
        await seed_orders(session)
        res_skip = await RefundResolutionAgent(gateway_client=gw_skip).run(
            session=session, api_key="tai_k", user_message="Refund ORD101"
        )
    assert res_skip.success is False
    assert res_skip.tool_calls[0].result["error"] == "PREREQUISITE_NOT_MET"
    # Truthfulness safeguard rewrote false success claim
    assert "processed successfully" not in res_skip.message.lower()

    # 2. Malformed JSON tool args handled gracefully
    gw_bad, _ = _mock_gateway_client(
        [
            _tool_resp("get_order", "{bad-json", "b1"),
            _text_resp("Please try again with your order ID."),
        ]
    )
    async with db_manager.session_factory() as session:
        res_bad = await RefundResolutionAgent(gateway_client=gw_bad).run(
            session=session, api_key="tai_k", user_message="Refund ORD101"
        )
    assert res_bad.tool_calls[0].succeeded is False
    assert res_bad.tool_calls[0].result["error"] == "INVALID_TOOL_ARGUMENTS"

    # 3. Max iteration cap prevents infinite tool loops
    gw_loop, seen_loop = _mock_gateway_client(
        [_tool_resp("get_order", {"order_id": "ORD101"}, "loop")]
    )
    async with db_manager.session_factory() as session:
        res_loop = await RefundResolutionAgent(gateway_client=gw_loop, max_iterations=3).run(
            session=session, api_key="tai_k", user_message="Refund ORD101"
        )
    assert res_loop.iterations == 3
    assert len(seen_loop) == 3
    assert "maximum" in res_loop.message.lower()


@pytest.mark.asyncio
async def test_agent_handles_gateway_budget_rejection_gracefully(
    db_manager: DatabaseManager,
    test_settings: Settings,
    fake_redis,
) -> None:
    gw_err, _ = _mock_gateway_client(
        [
            (
                429,
                {
                    "error": {
                        "message": "Your team's monthly budget has been exhausted.",
                        "code": "team_budget_exceeded",
                    }
                },
            )
        ]
    )
    app = create_app(
        settings=test_settings,
        db_manager=db_manager,
        redis_manager=fake_redis,
        refund_gateway_client=gw_err,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            team = (await client.post("/internal/teams", json={"name": "RA Team"})).json()
            key = (
                await client.post(
                    f"/internal/teams/{team['id']}/api-keys", json={"name": "ra-key"}
                )
            ).json()["api_key"]

            resp = await client.post(
                "/api/refund-agent/chat",
                headers={"Authorization": f"Bearer {key}"},
                json={"message": "Refund ORD101"},
            )
            assert resp.status_code == 429
            assert resp.json()["error"]["code"] == "team_budget_exceeded"


@pytest.mark.asyncio
async def test_refund_agent_end_to_end_through_real_gateway_emits_traces(
    db_manager: DatabaseManager,
    test_settings: Settings,
    fake_redis,
) -> None:
    """Routes every agent LLM round trip through the real /v1/chat/completions endpoint."""
    async with db_manager.session_factory() as session:
        await seed_orders(session)

    trace_pub = RecordingTracePublisher()
    scripted = ScriptedRefundProvider()
    registry = ProviderRegistry(providers=[scripted])

    holder: dict[str, httpx.AsyncClient] = {}

    def app_transport_dispatch(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("Sync transport not used")

    app = create_app(
        settings=test_settings,
        db_manager=db_manager,
        redis_manager=fake_redis,
        provider_registry=registry,
        trace_publisher=trace_pub,
    )
    # Point the refund agent's gateway client at the same in-process ASGI app!
    asgi_gw_http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://inprocess-gateway",
    )
    app_with_gw = create_app(
        settings=test_settings.model_copy(
            update={"tomato_gateway_url": "http://inprocess-gateway"}
        ),
        db_manager=db_manager,
        redis_manager=fake_redis,
        provider_registry=registry,
        trace_publisher=trace_pub,
        refund_gateway_client=TomatoGatewayClient(
            base_url="http://inprocess-gateway",
            http_client=asgi_gw_http,
        ),
    )
    # Re-bind the in-process transport to app_with_gw itself
    asgi_gw_http._transport = httpx.ASGITransport(app=app_with_gw)

    async with app_with_gw.router.lifespan_context(app_with_gw):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_with_gw),
            base_url="http://testserver",
        ) as client:
            health = await client.get("/api/refund-agent/health")
            assert health.status_code == 200
            assert health.json()["gateway_reachable"] is True

            # Unauthenticated access rejected
            assert (await client.get("/api/refund-agent/orders/ORD101")).status_code == 401
            assert (
                await client.post("/api/refund-agent/chat", json={"message": "Refund ORD101"})
            ).status_code == 401

            team = (await client.post("/internal/teams", json={"name": "E2E Refund Team"})).json()
            key = (
                await client.post(
                    f"/internal/teams/{team['id']}/api-keys", json={"name": "e2e-key"}
                )
            ).json()["api_key"]

            order_resp = await client.get(
                "/api/refund-agent/orders/ORD101",
                headers={"Authorization": f"Bearer {key}"},
            )
            assert order_resp.status_code == 200
            assert "customer_email" not in order_resp.json()

            chat_resp = await client.post(
                "/api/refund-agent/chat",
                headers={"Authorization": f"Bearer {key}"},
                json={"message": "I purchased order ORD101, arrived damaged. Can I get a refund?"},
            )
            assert chat_resp.status_code == 200
            data = chat_resp.json()
            assert data["success"] is True
            assert data["order_id"] == "ORD101"
            assert data["refund_status"] == "refunded"
            assert float(data["refund_amount"]) == 1500.0
            assert len(data["gateway_rounds"]) == 5
            assert len(scripted.calls) == 5

            # Every single gateway round trip emitted a real TraceEvent!
            assert len(trace_pub.events) == 5
            for ev in trace_pub.events:
                assert str(ev.team_id) == team["id"]
                assert ev.requested_model == "auto"
                assert ev.actual_provider == "gemini"
                assert ev.status == "success"
                assert (ev.total_tokens or 0) > 0

    await asgi_gw_http.aclose()
    del holder, app, app_transport_dispatch
