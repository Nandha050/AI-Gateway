from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_gateway_orchestrator,
    get_prompt_service,
    get_rate_limit_service,
)
from app.core.errors import ForbiddenError
from app.gateway.orchestrator import GatewayOrchestrator
from app.prompts.prompt_service import PromptService
from app.schemas.chat import ChatCompletionResponse
from app.schemas.prompts import (
    PromptAuditLogResponse,
    PromptCreate,
    PromptExecuteRequest,
    PromptListResponse,
    PromptPreviewRequest,
    PromptPublishRequest,
    PromptResponse,
    PromptRollbackRequest,
    PromptUpdate,
    PromptVersionCompareResponse,
    PromptVersionCreate,
    PromptVersionResponse,
    PromptVersionUpdateDraft,
)
from app.services.rate_limit_service import RateLimitService

router = APIRouter(prefix="/api/prompts", tags=["Prompt Registry"])


def _actor_id(auth: AuthenticatedContext, x_tomato_actor: str | None) -> str:
    if x_tomato_actor and x_tomato_actor.strip():
        return x_tomato_actor.strip()[:128]
    return f"api_key:{auth.api_key.id}"


def _require_admin(auth: AuthenticatedContext, action: str) -> None:
    role = getattr(auth.api_key, "role", "admin") or "admin"
    if role != "admin":
        raise ForbiddenError(
            f"Admin API key role is required to {action}.",
            code="insufficient_role",
        )


@router.post("", response_model=PromptResponse, status_code=status.HTTP_201_CREATED)
async def create_prompt(
    payload: PromptCreate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> PromptResponse:
    return await service.create_prompt(
        session,
        team_id=auth.team.id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
    )


@router.get("", response_model=PromptListResponse)
async def list_prompts(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    search: str | None = None,
    category: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PromptListResponse:
    data = await service.list_prompts(
        session,
        team_id=auth.team.id,
        search=search,
        category=category,
        page=page,
        page_size=page_size,
    )
    return PromptListResponse(**data)


@router.get("/{prompt_id}", response_model=PromptResponse)
async def get_prompt(
    prompt_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
) -> PromptResponse:
    return await service.get_prompt(session, team_id=auth.team.id, prompt_id=prompt_id)


@router.put("/{prompt_id}", response_model=PromptResponse)
async def update_prompt(
    prompt_id: uuid.UUID,
    payload: PromptUpdate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> PromptResponse:
    return await service.update_prompt(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
    )


@router.delete("/{prompt_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_prompt(
    prompt_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
) -> Response:
    _require_admin(auth, "delete prompts")
    await service.delete_prompt(session, team_id=auth.team.id, prompt_id=prompt_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{prompt_id}/versions",
    response_model=PromptVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_prompt_version(
    prompt_id: uuid.UUID,
    payload: PromptVersionCreate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> PromptVersionResponse:
    return await service.create_version(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
    )


@router.get("/{prompt_id}/versions", response_model=list[PromptVersionResponse])
async def list_prompt_versions(
    prompt_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
) -> list[PromptVersionResponse]:
    return await service.list_versions(session, team_id=auth.team.id, prompt_id=prompt_id)


# IMPORTANT: declare /versions/compare BEFORE /versions/{version_id} so FastAPI matches it!
@router.get("/{prompt_id}/versions/compare", response_model=PromptVersionCompareResponse)
async def compare_prompt_versions(
    prompt_id: uuid.UUID,
    from_version_id: Annotated[uuid.UUID, Query()],
    to_version_id: Annotated[uuid.UUID, Query()],
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
) -> PromptVersionCompareResponse:
    data = await service.compare(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        from_version_id=from_version_id,
        to_version_id=to_version_id,
    )
    return PromptVersionCompareResponse(**data)


@router.get("/{prompt_id}/versions/{version_id}", response_model=PromptVersionResponse)
async def get_prompt_version(
    prompt_id: uuid.UUID,
    version_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
) -> PromptVersionResponse:
    return await service.get_version(
        session, team_id=auth.team.id, prompt_id=prompt_id, version_id=version_id
    )


@router.put("/{prompt_id}/versions/{version_id}", response_model=PromptVersionResponse)
async def update_draft_prompt_version(
    prompt_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: PromptVersionUpdateDraft,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> PromptVersionResponse:
    return await service.update_draft_version(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        version_id=version_id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
    )


@router.post("/{prompt_id}/versions/{version_id}/publish", response_model=PromptVersionResponse)
async def publish_prompt_version(
    prompt_id: uuid.UUID,
    version_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    payload: PromptPublishRequest | None = None,
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> PromptVersionResponse:
    _require_admin(auth, "publish prompt versions")
    body = payload or PromptPublishRequest()
    return await service.publish(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        version_id=version_id,
        actor_id=_actor_id(auth, x_tomato_actor),
        archive_previous=body.archive_previous,
        reason=body.reason,
    )


@router.post("/{prompt_id}/versions/{version_id}/rollback", response_model=PromptResponse)
async def rollback_prompt_version(
    prompt_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: PromptRollbackRequest,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> PromptResponse:
    _require_admin(auth, "roll back prompt versions")
    return await service.rollback(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        version_id=version_id,
        actor_id=_actor_id(auth, x_tomato_actor),
        reason=payload.reason,
    )


@router.post("/{prompt_id}/preview")
async def preview_rendered_prompt(
    prompt_id: uuid.UUID,
    payload: PromptPreviewRequest,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
) -> dict[str, object]:
    prompt, version = await service.resolve_executable_version(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        version_id=payload.version_id,
        allow_draft=True,
    )
    rendered = service.render_version(version, payload.variables)
    return {
        "prompt_id": str(prompt.id),
        "version_id": str(version.id),
        "version_number": version.version_number,
        "status": version.status,
        "messages": [m.model_dump(exclude_none=True) for m in rendered],
    }


@router.get("/{prompt_id}/audit", response_model=PromptAuditLogResponse)
async def list_prompt_audit(
    prompt_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PromptAuditLogResponse:
    data = await service.list_audit_logs(
        session,
        team_id=auth.team.id,
        prompt_id=prompt_id,
        page=page,
        page_size=page_size,
    )
    return PromptAuditLogResponse(**data)


@router.post("/{prompt_id}/execute", response_model=ChatCompletionResponse)
async def execute_prompt(
    prompt_id: uuid.UUID,
    payload: PromptExecuteRequest,
    response: Response,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[PromptService, Depends(get_prompt_service)],
    orchestrator: Annotated[GatewayOrchestrator, Depends(get_gateway_orchestrator)],
    rate_limit_service: Annotated[RateLimitService, Depends(get_rate_limit_service)],
    x_tomato_chaos: Annotated[str | None, Header(alias="X-Tomato-Chaos")] = None,
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> ChatCompletionResponse | StreamingResponse:
    """Execute a published prompt version strictly through the central Tomato Gateway."""
    rl_result = await rate_limit_service.enforce(
        str(auth.api_key.id),
        key_override=auth.api_key.rpm_limit,
    )
    result, trace, version = await service.execute_prompt(
        session,
        orchestrator=orchestrator,
        team=auth.team,
        api_key_id=auth.api_key.id,
        prompt_id=prompt_id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
        chaos_header=x_tomato_chaos,
        allow_draft=False,
    )
    extra_headers = {
        **rl_result.to_headers(),
        **trace.to_headers(),
        "X-Tomato-Prompt-Id": str(prompt_id),
        "X-Tomato-Prompt-Version": str(version.version_number),
    }
    if payload.stream:
        return StreamingResponse(
            result,  # type: ignore[arg-type]
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
                **extra_headers,
            },
        )
    for k, v in extra_headers.items():
        response.headers[k] = v
    return result  # type: ignore[return-value]
