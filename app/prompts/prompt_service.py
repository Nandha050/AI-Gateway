from __future__ import annotations

import json
import math
import uuid
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, ForbiddenError, NotFoundError, PromptValidationError
from app.database.models import (
    Prompt,
    PromptAuditLog,
    PromptVersion,
    PromptVersionStatus,
    Team,
)
from app.gateway.fallback import ExecutionTrace
from app.gateway.orchestrator import GatewayOrchestrator
from app.prompts.prompt_publisher import publish_version, rollback_to_version
from app.prompts.prompt_renderer import render_prompt_messages
from app.prompts.prompt_validator import (
    compute_content_hash,
    slugify_prompt,
    validate_slug,
    validate_version_definition,
)
from app.prompts.prompt_versioning import (
    compare_versions,
    ensure_draft_mutable,
    next_version_number,
)
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse, ChatMessage, ResponseFormat
from app.schemas.prompts import (
    PromptCreate,
    PromptExecuteRequest,
    PromptGenerationConfig,
    PromptMessageTemplate,
    PromptModelPreferences,
    PromptResponse,
    PromptUpdate,
    PromptVariableDef,
    PromptVersionCreate,
    PromptVersionResponse,
    PromptVersionUpdateDraft,
)


def serialize_version(v: PromptVersion) -> PromptVersionResponse:
    return PromptVersionResponse(
        id=v.id,
        prompt_id=v.prompt_id,
        version_number=v.version_number,
        status=v.status,  # type: ignore[arg-type]
        messages=[PromptMessageTemplate(**m) for m in json.loads(v.messages)],
        variable_schema=[PromptVariableDef(**x) for x in json.loads(v.variable_schema)],
        model_preferences=PromptModelPreferences(**json.loads(v.model_preferences)),
        generation_config=PromptGenerationConfig(**json.loads(v.generation_config)),
        response_format=json.loads(v.response_format) if v.response_format else None,
        content_hash=v.content_hash,
        change_notes=v.change_notes,
        created_by=v.created_by,
        created_at=v.created_at,
        published_at=v.published_at,
    )


class PromptService:
    """Team-isolated prompt registry service executing prompts via GatewayOrchestrator."""

    async def _log(
        self,
        session: AsyncSession,
        *,
        prompt_id: uuid.UUID,
        team_id: uuid.UUID,
        actor_id: str,
        action: str,
        version_id: uuid.UUID | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            PromptAuditLog(
                prompt_id=prompt_id,
                version_id=version_id,
                team_id=team_id,
                actor_id=actor_id,
                action=action,
                details=json.dumps(details or {}),
            )
        )

    async def _build_prompt_response(
        self, session: AsyncSession, prompt: Prompt
    ) -> PromptResponse:
        versions = (
            await session.execute(
                select(
                    PromptVersion.id,
                    PromptVersion.version_number,
                    PromptVersion.status,
                ).where(PromptVersion.prompt_id == prompt.id)
            )
        ).all()
        active_num: int | None = None
        latest_num: int | None = None
        latest_draft_num: int | None = None
        for vid, vnum, vstatus in versions:
            if latest_num is None or vnum > latest_num:
                latest_num = vnum
            if vid == prompt.active_version_id:
                active_num = vnum
            if vstatus == PromptVersionStatus.DRAFT.value and (
                latest_draft_num is None or vnum > latest_draft_num
            ):
                latest_draft_num = vnum

        return PromptResponse(
            id=prompt.id,
            team_id=prompt.team_id,
            name=prompt.name,
            slug=prompt.slug,
            description=prompt.description,
            category=prompt.category,
            tags=json.loads(prompt.tags or "[]"),
            active_version_id=prompt.active_version_id,
            active_version_number=active_num,
            latest_version_number=latest_num,
            latest_draft_version_number=latest_draft_num,
            created_by=prompt.created_by,
            created_at=prompt.created_at,
            updated_at=prompt.updated_at,
        )

    async def get_prompt_row(
        self, session: AsyncSession, team_id: uuid.UUID, prompt_id: uuid.UUID
    ) -> Prompt:
        prompt = (
            await session.execute(
                select(Prompt).where(Prompt.id == prompt_id, Prompt.team_id == team_id)
            )
        ).scalar_one_or_none()
        if prompt is None:
            raise NotFoundError(
                f"Prompt '{prompt_id}' not found for this team.",
                code="prompt_not_found",
            )
        return prompt

    async def get_version_row(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> tuple[Prompt, PromptVersion]:
        prompt = await self.get_prompt_row(session, team_id, prompt_id)
        version = (
            await session.execute(
                select(PromptVersion).where(
                    PromptVersion.id == version_id,
                    PromptVersion.prompt_id == prompt.id,
                )
            )
        ).scalar_one_or_none()
        if version is None:
            raise NotFoundError(
                f"Prompt version '{version_id}' not found for prompt '{prompt_id}'.",
                code="prompt_version_not_found",
            )
        return prompt, version

    async def create_prompt(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        payload: PromptCreate,
        actor_id: str,
    ) -> PromptResponse:
        slug = validate_slug(payload.slug) if payload.slug else slugify_prompt(payload.name)
        existing = (
            await session.execute(
                select(Prompt.id).where(Prompt.team_id == team_id, Prompt.slug == slug)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(
                f"A prompt with slug '{slug}' already exists for this team.",
                code="prompt_slug_exists",
            )

        prompt = Prompt(
            team_id=team_id,
            name=payload.name.strip(),
            slug=slug,
            description=payload.description,
            category=payload.category.strip().lower(),
            tags=json.dumps([t.strip() for t in payload.tags if t.strip()]),
            created_by=actor_id,
        )
        session.add(prompt)
        await session.flush()

        initial_version_id: uuid.UUID | None = None
        if payload.messages:
            validate_version_definition(
                payload.messages,
                payload.variable_schema,
                payload.response_format,
            )
            msgs_dict = [m.model_dump() for m in payload.messages]
            vars_dict = [v.model_dump() for v in payload.variable_schema]
            mp_dict = payload.model_preferences.model_dump()
            gc_dict = payload.generation_config.model_dump(exclude_none=True)
            v = PromptVersion(
                prompt_id=prompt.id,
                version_number=1,
                status=PromptVersionStatus.DRAFT.value,
                messages=json.dumps(msgs_dict),
                variable_schema=json.dumps(vars_dict),
                model_preferences=json.dumps(mp_dict),
                generation_config=json.dumps(gc_dict),
                response_format=(
                    json.dumps(payload.response_format) if payload.response_format else None
                ),
                content_hash=compute_content_hash(
                    messages=msgs_dict,
                    variable_schema=vars_dict,
                    model_preferences=mp_dict,
                    generation_config=gc_dict,
                    response_format=payload.response_format,
                ),
                change_notes=payload.change_notes,
                created_by=actor_id,
            )
            session.add(v)
            await session.flush()
            initial_version_id = v.id

        await self._log(
            session,
            prompt_id=prompt.id,
            team_id=team_id,
            actor_id=actor_id,
            action="create",
            version_id=initial_version_id,
            details={"slug": slug, "category": prompt.category},
        )
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise ConflictError(
                f"A prompt with slug '{slug}' already exists for this team.",
                code="prompt_slug_exists",
            ) from exc
        await session.refresh(prompt)
        return await self._build_prompt_response(session, prompt)

    async def list_prompts(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        search: str | None = None,
        category: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        filters = [Prompt.team_id == team_id]
        if category and category.strip():
            filters.append(Prompt.category == category.strip().lower())
        if search and search.strip():
            like = f"%{search.strip()}%"
            filters.append(Prompt.name.ilike(like) | Prompt.slug.ilike(like) | Prompt.description.ilike(like))

        total = int(
            (await session.execute(select(func.count(Prompt.id)).where(*filters))).scalar_one() or 0
        )
        rows = (
            await session.execute(
                select(Prompt)
                .where(*filters)
                .order_by(Prompt.updated_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        items = [await self._build_prompt_response(session, r) for r in rows]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, math.ceil(total / page_size)) if total else 1,
        }

    async def get_prompt(
        self, session: AsyncSession, *, team_id: uuid.UUID, prompt_id: uuid.UUID
    ) -> PromptResponse:
        prompt = await self.get_prompt_row(session, team_id, prompt_id)
        return await self._build_prompt_response(session, prompt)

    async def update_prompt(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        payload: PromptUpdate,
        actor_id: str,
    ) -> PromptResponse:
        prompt = await self.get_prompt_row(session, team_id, prompt_id)
        changes: dict[str, Any] = {}
        if payload.name is not None:
            prompt.name = payload.name.strip()
            changes["name"] = prompt.name
        if payload.description is not None:
            prompt.description = payload.description
            changes["description"] = True
        if payload.category is not None:
            prompt.category = payload.category.strip().lower()
            changes["category"] = prompt.category
        if payload.tags is not None:
            prompt.tags = json.dumps([t.strip() for t in payload.tags if t.strip()])
            changes["tags"] = json.loads(prompt.tags)
        await self._log(
            session,
            prompt_id=prompt.id,
            team_id=team_id,
            actor_id=actor_id,
            action="update_metadata",
            details=changes,
        )
        await session.commit()
        await session.refresh(prompt)
        return await self._build_prompt_response(session, prompt)

    async def delete_prompt(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
    ) -> None:
        prompt = await self.get_prompt_row(session, team_id, prompt_id)
        await session.delete(prompt)
        await session.commit()

    async def create_version(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        payload: PromptVersionCreate,
        actor_id: str,
    ) -> PromptVersionResponse:
        prompt = await self.get_prompt_row(session, team_id, prompt_id)
        validate_version_definition(
            payload.messages,
            payload.variable_schema,
            payload.response_format,
        )

        msgs_dict = [m.model_dump() for m in payload.messages]
        vars_dict = [v.model_dump() for v in payload.variable_schema]
        mp_dict = payload.model_preferences.model_dump()
        gc_dict = payload.generation_config.model_dump(exclude_none=True)
        content_hash = compute_content_hash(
            messages=msgs_dict,
            variable_schema=vars_dict,
            model_preferences=mp_dict,
            generation_config=gc_dict,
            response_format=payload.response_format,
        )

        # Retry briefly on unique constraint collision for concurrency-safe version numbering.
        last_exc: Exception | None = None
        for _ in range(3):
            vnum = await next_version_number(session, prompt.id)
            version = PromptVersion(
                prompt_id=prompt.id,
                version_number=vnum,
                status=PromptVersionStatus.DRAFT.value,
                messages=json.dumps(msgs_dict),
                variable_schema=json.dumps(vars_dict),
                model_preferences=json.dumps(mp_dict),
                generation_config=json.dumps(gc_dict),
                response_format=(
                    json.dumps(payload.response_format) if payload.response_format else None
                ),
                content_hash=content_hash,
                change_notes=payload.change_notes,
                created_by=actor_id,
            )
            session.add(version)
            try:
                await session.flush()
                await self._log(
                    session,
                    prompt_id=prompt.id,
                    version_id=version.id,
                    team_id=team_id,
                    actor_id=actor_id,
                    action="create_version",
                    details={
                        "version_number": vnum,
                        "base_version_id": str(payload.base_version_id)
                        if payload.base_version_id
                        else None,
                        "change_notes": payload.change_notes,
                    },
                )
                await session.commit()
                await session.refresh(version)
                return serialize_version(version)
            except IntegrityError as exc:
                await session.rollback()
                last_exc = exc
        raise ConflictError(
            "Concurrent version creation conflict; please retry.",
            code="version_conflict",
        ) from last_exc

    async def update_draft_version(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        version_id: uuid.UUID,
        payload: PromptVersionUpdateDraft,
        actor_id: str,
    ) -> PromptVersionResponse:
        prompt, version = await self.get_version_row(session, team_id, prompt_id, version_id)
        ensure_draft_mutable(version)

        msgs = (
            payload.messages
            if payload.messages is not None
            else [PromptMessageTemplate(**m) for m in json.loads(version.messages)]
        )
        vschema = (
            payload.variable_schema
            if payload.variable_schema is not None
            else [PromptVariableDef(**x) for x in json.loads(version.variable_schema)]
        )
        mp = (
            payload.model_preferences
            if payload.model_preferences is not None
            else PromptModelPreferences(**json.loads(version.model_preferences))
        )
        gc = (
            payload.generation_config
            if payload.generation_config is not None
            else PromptGenerationConfig(**json.loads(version.generation_config))
        )
        rf = (
            payload.response_format
            if payload.response_format is not None
            else (json.loads(version.response_format) if version.response_format else None)
        )

        validate_version_definition(msgs, vschema, rf)

        msgs_dict = [m.model_dump() for m in msgs]
        vars_dict = [v.model_dump() for v in vschema]
        mp_dict = mp.model_dump()
        gc_dict = gc.model_dump(exclude_none=True)
        version.messages = json.dumps(msgs_dict)
        version.variable_schema = json.dumps(vars_dict)
        version.model_preferences = json.dumps(mp_dict)
        version.generation_config = json.dumps(gc_dict)
        version.response_format = json.dumps(rf) if rf is not None else None
        if payload.change_notes is not None:
            version.change_notes = payload.change_notes
        version.content_hash = compute_content_hash(
            messages=msgs_dict,
            variable_schema=vars_dict,
            model_preferences=mp_dict,
            generation_config=gc_dict,
            response_format=rf,
        )
        await self._log(
            session,
            prompt_id=prompt.id,
            version_id=version.id,
            team_id=team_id,
            actor_id=actor_id,
            action="update_draft",
            details={"version_number": version.version_number},
        )
        await session.commit()
        await session.refresh(version)
        return serialize_version(version)

    async def list_versions(
        self, session: AsyncSession, *, team_id: uuid.UUID, prompt_id: uuid.UUID
    ) -> list[PromptVersionResponse]:
        prompt = await self.get_prompt_row(session, team_id, prompt_id)
        rows = (
            await session.execute(
                select(PromptVersion)
                .where(PromptVersion.prompt_id == prompt.id)
                .order_by(PromptVersion.version_number.desc())
            )
        ).scalars().all()
        return [serialize_version(r) for r in rows]

    async def get_version(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> PromptVersionResponse:
        _, version = await self.get_version_row(session, team_id, prompt_id, version_id)
        return serialize_version(version)

    async def publish(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        version_id: uuid.UUID,
        actor_id: str,
        archive_previous: bool = False,
        reason: str = "",
    ) -> PromptVersionResponse:
        prompt, version = await self.get_version_row(session, team_id, prompt_id, version_id)
        await publish_version(
            session,
            prompt=prompt,
            version=version,
            actor_id=actor_id,
            archive_previous=archive_previous,
            reason=reason,
        )
        await session.commit()
        await session.refresh(version)
        return serialize_version(version)

    async def rollback(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        version_id: uuid.UUID,
        actor_id: str,
        reason: str,
    ) -> PromptResponse:
        prompt, target = await self.get_version_row(session, team_id, prompt_id, version_id)
        await rollback_to_version(
            session,
            prompt=prompt,
            target_version=target,
            actor_id=actor_id,
            reason=reason,
        )
        await session.commit()
        await session.refresh(prompt)
        return await self._build_prompt_response(session, prompt)

    async def compare(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        from_version_id: uuid.UUID,
        to_version_id: uuid.UUID,
    ) -> dict[str, Any]:
        _, v_from = await self.get_version_row(session, team_id, prompt_id, from_version_id)
        _, v_to = await self.get_version_row(session, team_id, prompt_id, to_version_id)
        return compare_versions(v_from, v_to)

    async def list_audit_logs(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        await self.get_prompt_row(session, team_id, prompt_id)
        filters = [
            PromptAuditLog.team_id == team_id,
            PromptAuditLog.prompt_id == prompt_id,
        ]
        total = int(
            (await session.execute(select(func.count(PromptAuditLog.id)).where(*filters))).scalar_one()
            or 0
        )
        rows = (
            await session.execute(
                select(PromptAuditLog)
                .where(*filters)
                .order_by(PromptAuditLog.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        return {
            "items": [
                {
                    "id": r.id,
                    "prompt_id": r.prompt_id,
                    "version_id": r.version_id,
                    "team_id": r.team_id,
                    "actor_id": r.actor_id,
                    "action": r.action,
                    "details": json.loads(r.details or "{}"),
                    "created_at": r.created_at,
                }
                for r in rows
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, math.ceil(total / page_size)) if total else 1,
        }

    def render_version(
        self,
        version: PromptVersion,
        variables: dict[str, Any],
    ) -> list[ChatMessage]:
        templates = [PromptMessageTemplate(**m) for m in json.loads(version.messages)]
        vschema = [PromptVariableDef(**x) for x in json.loads(version.variable_schema)]
        return render_prompt_messages(
            templates=templates,
            variable_schema=vschema,
            variables=variables,
        )

    def build_chat_request(
        self,
        version: PromptVersion,
        *,
        variables: dict[str, Any],
        model_override: str | None = None,
        temperature_override: float | None = None,
        max_tokens_override: int | None = None,
        stream: bool = False,
    ) -> tuple[ChatCompletionRequest, str | None]:
        rendered = self.render_version(version, variables)
        mp = PromptModelPreferences(**json.loads(version.model_preferences))
        gc = PromptGenerationConfig(**json.loads(version.generation_config))
        rf_raw = json.loads(version.response_format) if version.response_format else None
        rf = ResponseFormat.model_validate(rf_raw) if rf_raw else None

        model = (model_override or mp.default_model or "auto").strip()
        temperature = temperature_override if temperature_override is not None else gc.temperature
        max_tokens = max_tokens_override if max_tokens_override is not None else gc.max_tokens

        return (
            ChatCompletionRequest(
                model=model,
                messages=rendered,
                temperature=temperature,
                max_tokens=max_tokens,
                stop=gc.stop,
                stream=stream,
                response_format=rf,
            ),
            mp.routing_strategy,
        )

    async def resolve_executable_version(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        prompt_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
        allow_draft: bool = False,
    ) -> tuple[Prompt, PromptVersion]:
        prompt = await self.get_prompt_row(session, team_id, prompt_id)
        if version_id is not None:
            _, version = await self.get_version_row(session, team_id, prompt_id, version_id)
            if version.status == PromptVersionStatus.DRAFT.value and not allow_draft:
                raise ForbiddenError(
                    "Unpublished draft prompt versions cannot be executed through production prompt execution.",
                    code="draft_execution_forbidden",
                )
            return prompt, version

        if prompt.active_version_id is None:
            raise PromptValidationError(
                f"Prompt '{prompt.slug}' has no published active version.",
                code="no_published_version",
                status_code=400,
            )
        _, version = await self.get_version_row(
            session, team_id, prompt_id, prompt.active_version_id
        )
        return prompt, version

    async def execute_prompt(
        self,
        session: AsyncSession,
        *,
        orchestrator: GatewayOrchestrator,
        team: Team,
        api_key_id: uuid.UUID | None,
        prompt_id: uuid.UUID,
        payload: PromptExecuteRequest,
        actor_id: str,
        chaos_header: str | None = None,
        allow_draft: bool = False,
    ) -> tuple[ChatCompletionResponse | AsyncIterator[str], ExecutionTrace, PromptVersion]:
        prompt, version = await self.resolve_executable_version(
            session,
            team_id=team.id,
            prompt_id=prompt_id,
            version_id=payload.version_id,
            allow_draft=allow_draft,
        )
        chat_req, default_strategy = self.build_chat_request(
            version,
            variables=payload.variables,
            model_override=payload.model,
            temperature_override=payload.temperature,
            max_tokens_override=payload.max_tokens,
            stream=payload.stream,
        )
        strategy = payload.strategy or default_strategy

        await self._log(
            session,
            prompt_id=prompt.id,
            version_id=version.id,
            team_id=team.id,
            actor_id=actor_id,
            action="execute",
            details={
                "version_number": version.version_number,
                "model": chat_req.model,
                "stream": payload.stream,
            },
        )
        await session.commit()

        if payload.stream:
            stream_iter, trace = await orchestrator.open_stream(
                chat_req,
                team=team,
                api_key_id=api_key_id,
                requested_strategy=strategy,
                chaos_header=chaos_header,
                usage_source="prompt_execute",
                prompt_id=prompt.id,
                prompt_version_id=version.id,
            )
            return stream_iter, trace, version

        response, trace = await orchestrator.complete(
            chat_req,
            team=team,
            api_key_id=api_key_id,
            requested_strategy=strategy,
            chaos_header=chaos_header,
            usage_source="prompt_execute",
            prompt_id=prompt.id,
            prompt_version_id=version.id,
        )
        return response, trace, version
