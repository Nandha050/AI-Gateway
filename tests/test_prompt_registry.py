from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.core.errors import PromptValidationError
from app.database.connection import DatabaseManager
from app.database.models import Team, UsageRecord
from app.prompts.prompt_renderer import render_prompt_messages
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    ChatMessage,
    UsageInfo,
)
from app.schemas.prompts import PromptMessageTemplate, PromptVariableDef
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry


class StubGatewayProvider(BaseLLMProvider):
    def __init__(self, name: str = "gemini", model: str = "gemini-2.5-flash") -> None:
        self._name = name
        self._model = model
        self.calls: list[list[ChatMessage]] = []

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._model)

    def supports_model(self, model: str) -> bool:
        return model == self._model

    async def chat_completion(self, request) -> ChatCompletionResponse:  # type: ignore[no-untyped-def]
        self.calls.append(request.messages)
        joined = " | ".join(m.content or "" for m in request.messages)
        return ChatCompletionResponse(
            id=f"chatcmpl-p-{len(self.calls)}",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content=f"OK: {joined[:80]}"),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        )

    async def stream_chat_completion(self, request) -> AsyncIterator[ChatCompletionChunk]:  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def close(self) -> None:
        return None


def test_prompt_renderer_safety_and_validation() -> None:
    templates = [
        PromptMessageTemplate(role="developer", content="Be polite to {{name}}."),
        PromptMessageTemplate(role="user", content="Question: {{q}}. Priority={{prio}}."),
    ]
    schema = [
        PromptVariableDef(name="name", type="string", required=True),
        PromptVariableDef(name="q", type="string", required=True),
        PromptVariableDef(name="prio", type="integer", required=False, default=1),
    ]
    rendered = render_prompt_messages(
        templates=templates,
        variable_schema=schema,
        variables={"name": "{{q}}", "q": "Where is my order?"},
    )
    assert rendered[0].role == "system"  # developer normalized
    # Non-recursive literal substitution!
    assert rendered[0].content == "Be polite to {{q}}."
    assert rendered[1].content == "Question: Where is my order?. Priority=1."

    # Missing required variable must error (never empty string)
    with pytest.raises(PromptValidationError, match="Missing required prompt variable"):
        render_prompt_messages(templates=templates, variable_schema=schema, variables={"name": "A"})

    # Invalid type must error
    with pytest.raises(PromptValidationError, match="must be an integer"):
        render_prompt_messages(
            templates=templates,
            variable_schema=schema,
            variables={"name": "A", "q": "Hi", "prio": "high"},
        )

    # Malicious / unsupported template syntax rejected
    for bad in (
        "{% import os %}",
        "Hello {{ user.__class__ }}",
        "Run ${id}",
        "Unclosed {{var",
        "Bad {{ 1 + 1 }}",
    ):
        with pytest.raises(PromptValidationError):
            render_prompt_messages(
                templates=[PromptMessageTemplate(role="user", content=bad)],
                variable_schema=[],
                variables={},
            )


async def test_prompt_lifecycle_immutability_rollback_isolation_and_rbac(
    async_client: httpx.AsyncClient,
    team_and_key: tuple[dict[str, object], dict[str, object]],
    provider_registry: ProviderRegistry,
    db_manager: DatabaseManager,
) -> None:
    stub = StubGatewayProvider("gemini", "gemini-2.5-flash")
    provider_registry.register(stub)

    team_a, key_a = team_and_key
    headers_a = {"Authorization": f"Bearer {key_a['api_key']}", "X-Tomato-Actor": "alice"}

    # Create a non-admin member key on Team A + a separate Team B
    member_key = (
        await async_client.post(
            f"/internal/teams/{team_a['id']}/api-keys",
            json={"name": "member-key", "role": "member"},
        )
    ).json()
    headers_member = {"Authorization": f"Bearer {member_key['api_key']}"}

    team_b = (await async_client.post("/internal/teams", json={"name": "Team Beta"})).json()
    key_b = (
        await async_client.post(f"/internal/teams/{team_b['id']}/api-keys", json={"name": "kb"})
    ).json()
    headers_b = {"Authorization": f"Bearer {key_b['api_key']}"}

    # 1. Create prompt with initial v1 draft
    resp = await async_client.post(
        "/api/prompts",
        headers=headers_a,
        json={
            "name": "Customer Support",
            "category": "customer-support",
            "tags": ["support"],
            "messages": [
                {"role": "system", "content": "Be concise."},
                {"role": "user", "content": "Hi {{customer_name}}, issue: {{question}}"},
            ],
            "variable_schema": [
                {"name": "customer_name", "type": "string", "required": True},
                {"name": "question", "type": "string", "required": True},
            ],
            "model_preferences": {"default_model": "gemini-2.5-flash"},
            "change_notes": "Initial v1",
        },
    )
    assert resp.status_code == 201
    prompt = resp.json()
    pid = prompt["id"]

    # Duplicate slug rejected for same team, allowed for Team B
    dup = await async_client.post(
        "/api/prompts",
        headers=headers_a,
        json={"name": "Customer Support", "slug": prompt["slug"]},
    )
    assert dup.status_code == 409
    assert (
        await async_client.post(
            "/api/prompts",
            headers=headers_b,
            json={"name": "Customer Support", "slug": prompt["slug"]},
        )
    ).status_code == 201

    # Team B MUST NOT access Team A's prompt
    assert (await async_client.get(f"/api/prompts/{pid}", headers=headers_b)).status_code == 404

    # List versions -> v1 draft
    versions = (await async_client.get(f"/api/prompts/{pid}/versions", headers=headers_a)).json()
    assert len(versions) == 1
    v1_id = versions[0]["id"]
    assert versions[0]["status"] == "draft"

    # Edit draft v1 is allowed
    edited = await async_client.put(
        f"/api/prompts/{pid}/versions/{v1_id}",
        headers=headers_a,
        json={"change_notes": "Refined v1 draft"},
    )
    assert edited.status_code == 200
    assert edited.json()["change_notes"] == "Refined v1 draft"

    # Executing unpublished draft via /execute MUST be rejected!
    assert (
        await async_client.post(
            f"/api/prompts/{pid}/execute",
            headers=headers_a,
            json={"version_id": v1_id, "variables": {"customer_name": "R", "question": "Q"}},
        )
    ).status_code == 403

    # Non-admin member cannot publish
    assert (
        await async_client.post(
            f"/api/prompts/{pid}/versions/{v1_id}/publish",
            headers=headers_member,
            json={},
        )
    ).status_code == 403

    # Admin publishes v1
    pub_v1 = await async_client.post(
        f"/api/prompts/{pid}/versions/{v1_id}/publish",
        headers=headers_a,
        json={"reason": "First release"},
    )
    assert pub_v1.status_code == 200
    assert pub_v1.json()["status"] == "published"

    # Published v1 MUST be immutable (409)
    assert (
        await async_client.put(
            f"/api/prompts/{pid}/versions/{v1_id}",
            headers=headers_a,
            json={"change_notes": "Illegal mutation"},
        )
    ).status_code == 409

    # Create v2 draft, compare diff, publish v2
    v2 = (
        await async_client.post(
            f"/api/prompts/{pid}/versions",
            headers=headers_a,
            json={
                "messages": [
                    {"role": "system", "content": "Be very empathetic and concise."},
                    {"role": "user", "content": "Hi {{customer_name}}, issue: {{question}}"},
                ],
                "variable_schema": [
                    {"name": "customer_name", "type": "string", "required": True},
                    {"name": "question", "type": "string", "required": True},
                ],
                "model_preferences": {"default_model": "auto"},
                "change_notes": "Added empathy",
            },
        )
    ).json()
    assert v2["version_number"] == 2
    v2_id = v2["id"]

    diff = (
        await async_client.get(
            f"/api/prompts/{pid}/versions/compare?from_version_id={v1_id}&to_version_id={v2_id}",
            headers=headers_a,
        )
    ).json()
    assert diff["content_changed"] is True
    assert "empathetic" in diff["unified_diff"]

    assert (
        await async_client.post(
            f"/api/prompts/{pid}/versions/{v2_id}/publish",
            headers=headers_a,
            json={},
        )
    ).status_code == 200

    # Execute active published v2 through the central gateway (PII redacted too!)
    exec_resp = await async_client.post(
        f"/api/prompts/{pid}/execute",
        headers=headers_a,
        json={
            "variables": {
                "customer_name": "Rahul",
                "question": "Email me at rahul@example.com about my order.",
            },
            "model": "gemini-2.5-flash",
        },
    )
    assert exec_resp.status_code == 200
    assert exec_resp.headers.get("x-tomato-prompt-version") == "2"
    assert exec_resp.headers.get("x-tomato-pii-redacted") == "true"
    assert "rahul@example.com" not in exec_resp.json()["choices"][0]["message"]["content"]

    # Rollback to v1 -> active pointer changes, v2 stays in version history!
    rb = await async_client.post(
        f"/api/prompts/{pid}/versions/{v1_id}/rollback",
        headers=headers_a,
        json={"reason": "Revert tone change"},
    )
    assert rb.status_code == 200
    assert rb.json()["active_version_id"] == v1_id
    all_versions = (await async_client.get(f"/api/prompts/{pid}/versions", headers=headers_a)).json()
    assert len(all_versions) == 2  # v2 NOT deleted!

    # Audit trail records create, update_draft, publish, create_version, execute, rollback
    audit = (await async_client.get(f"/api/prompts/{pid}/audit", headers=headers_a)).json()
    actions = {item["action"] for item in audit["items"]}
    assert {"create", "publish", "execute", "rollback"}.issubset(actions)

    # UsageRecord tagged with usage_source='prompt_execute'
    async with db_manager.session_factory() as s:
        rec = (
            await s.execute(
                select(UsageRecord).where(UsageRecord.usage_source == "prompt_execute")
            )
        ).scalar_one()
        assert str(rec.prompt_version_id) == v2_id
