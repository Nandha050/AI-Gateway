from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import ToolValidationError
from app.providers.gemini_provider import GeminiProvider
from app.providers.openai_provider import OpenAIProvider
from app.providers.registry import ProviderRegistry
from app.schemas.chat import (
    ChatCompletionRequest,
    ChatMessage,
    FunctionDefinition,
    ToolCall,
    ToolCallFunction,
    ToolDefinition,
)
from app.services.tool_call_service import ToolCallService


MULTIPLY_TOOL = {
    "type": "function",
    "function": {
        "name": "multiply",
        "description": "Multiply two numbers",
        "parameters": {
            "type": "object",
            "properties": {
                "a": {"type": "number"},
                "b": {"type": "number"},
            },
            "required": ["a", "b"],
        },
    },
}

WEATHER_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get weather for a city",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}


class AsyncSSEStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def test_tool_call_service_validates_definitions() -> None:
    svc = ToolCallService()
    tool = ToolDefinition.model_validate(MULTIPLY_TOOL)
    svc.validate_tool_definitions([tool])

    with pytest.raises(ToolValidationError):
        svc.validate_tool_definitions([tool, tool])

    bad_schema_tool = ToolDefinition(
        type="function",
        function=FunctionDefinition(name="bad", parameters={"type": "not-a-valid-type"}),
    )
    with pytest.raises(ToolValidationError):
        svc.validate_tool_definitions([bad_schema_tool])


def test_tool_call_service_rejects_invalid_arguments() -> None:
    svc = ToolCallService()
    tools = [ToolDefinition.model_validate(MULTIPLY_TOOL)]

    bad_json = [
        ToolCall(id="call_1", function=ToolCallFunction(name="multiply", arguments="{bad"))
    ]
    with pytest.raises(ToolValidationError):
        svc.validate_tool_calls(bad_json, tools)

    wrong_type = [
        ToolCall(
            id="call_2",
            function=ToolCallFunction(name="multiply", arguments='{"a": "oops", "b": 4}'),
        )
    ]
    with pytest.raises(ToolValidationError):
        svc.validate_tool_calls(wrong_type, tools)

    unknown_fn = [
        ToolCall(id="call_3", function=ToolCallFunction(name="exec_shell", arguments="{}"))
    ]
    with pytest.raises(ToolValidationError):
        svc.validate_tool_calls(unknown_fn, tools)


async def test_openai_multiple_tool_calls_and_roundtrip(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    captured_bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
        if any(m.get("role") == "tool" for m in body["messages"]):
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-tc-final",
                    "created": 1700000501,
                    "model": "gpt-4o-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "25 * 4 is 100 and Paris is sunny.",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-tc-1",
                "created": 1700000500,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_mul",
                                    "type": "function",
                                    "function": {"name": "multiply", "arguments": '{"a": 25, "b": 4}'},
                                },
                                {
                                    "id": "call_wx",
                                    "type": "function",
                                    "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'},
                                },
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 15, "total_tokens": 35},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider_registry.register(OpenAIProvider(test_settings, http_client=client))
    _team, api_key = team_and_key
    headers = {"Authorization": f"Bearer {api_key['api_key']}"}

    try:
        r1 = await async_client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "25*4 and Paris weather?"}],
                "tools": [MULTIPLY_TOOL, WEATHER_TOOL],
                "tool_choice": "auto",
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["choices"][0]["finish_reason"] == "tool_calls"
        calls = d1["choices"][0]["message"]["tool_calls"]
        assert len(calls) == 2
        assert calls[0]["id"] == "call_mul"
        assert calls[0]["function"]["name"] == "multiply"
        assert json.loads(calls[0]["function"]["arguments"]) == {"a": 25, "b": 4}

        r2 = await async_client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "gpt-4o-mini",
                "messages": [
                    {"role": "user", "content": "25*4 and Paris weather?"},
                    {"role": "assistant", "content": None, "tool_calls": calls},
                    {"role": "tool", "tool_call_id": "call_mul", "name": "multiply", "content": "100"},
                    {"role": "tool", "tool_call_id": "call_wx", "name": "get_weather", "content": '{"temp": 22, "sky": "sunny"}'},
                ],
                "tools": [MULTIPLY_TOOL, WEATHER_TOOL],
            },
        )
        assert r2.status_code == 200
        assert "100" in r2.json()["choices"][0]["message"]["content"]
        assert captured_bodies[1]["messages"][2]["role"] == "tool"
    finally:
        await client.aclose()


async def test_gemini_tool_call_conversion_and_response(test_settings: Settings) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "index": 0,
                        "content": {
                            "role": "model",
                            "parts": [
                                {"functionCall": {"name": "multiply", "args": {"a": 25, "b": 4}}}
                            ],
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 8, "totalTokenCount": 20},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(test_settings, http_client=client)
    try:
        req = ChatCompletionRequest(
            model="gemini-3.5-flash-lite",
            messages=[ChatMessage(role="user", content="What is 25 * 4?")],
            tools=[ToolDefinition.model_validate(MULTIPLY_TOOL)],
            tool_choice="auto",
        )
        res = await provider.chat_completion(req)
    finally:
        await client.aclose()

    assert captured["tools"][0]["functionDeclarations"][0]["name"] == "multiply"
    assert captured["toolConfig"]["functionCallingConfig"]["mode"] == "AUTO"
    assert res.choices[0].finish_reason == "tool_calls"
    tc = res.choices[0].message.tool_calls
    assert tc is not None and len(tc) == 1
    assert tc[0].id.startswith("call_")
    assert tc[0].function.name == "multiply"
    assert json.loads(tc[0].function.arguments) == {"a": 25, "b": 4}


async def test_streaming_tool_call_deltas_openai(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    sse_bytes = [
        b'data: {"id":"chatcmpl-tcs1","created":1700000600,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_99","type":"function","function":{"name":"multiply","arguments":""}}]},"finish_reason":null}]}\n\n',
        b'data: {"id":"chatcmpl-tcs1","created":1700000600,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"a\\":25,"}}]},"finish_reason":null}]}\n\n',
        b'data: {"id":"chatcmpl-tcs1","created":1700000600,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"b\\":4}"}}]},"finish_reason":"tool_calls"}]}\n\n',
        b"data: [DONE]\n\n",
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=AsyncSSEStream(sse_bytes),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider_registry.register(OpenAIProvider(test_settings, http_client=client))
    _team, api_key = team_and_key

    try:
        resp = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "25 * 4"}],
                "tools": [MULTIPLY_TOOL],
                "stream": True,
            },
        )
    finally:
        await client.aclose()

    assert resp.status_code == 200
    events = [line[5:].strip() for line in resp.text.splitlines() if line.startswith("data:")]
    assert events[-1] == "[DONE]"
    chunks = [json.loads(e) for e in events[:-1]]
    assert chunks[0]["choices"][0]["delta"]["tool_calls"][0]["function"]["name"] == "multiply"
    args_joined = "".join(
        c["choices"][0]["delta"]["tool_calls"][0]["function"].get("arguments", "")
        for c in chunks
    )
    assert json.loads(args_joined) == {"a": 25, "b": 4}
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"
