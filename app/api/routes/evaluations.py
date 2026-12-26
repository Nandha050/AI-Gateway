from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_comparison_service,
    get_db_session,
    get_evaluation_runner,
    get_evaluation_service,
)
from app.core.errors import ForbiddenError
from app.evaluations.comparison_service import ComparisonService
from app.evaluations.evaluation_runner import EvaluationRunner
from app.evaluations.evaluation_service import EvaluationService
from app.schemas.evaluations import (
    EvaluationCompareCreate,
    EvaluationCompareResponse,
    EvaluationReportResponse,
    EvaluationResultsResponse,
    EvaluationRunCreate,
    EvaluationRunListResponse,
    EvaluationRunResponse,
)

router = APIRouter(prefix="/api/eval", tags=["Evaluations"])


def _actor_id(auth: AuthenticatedContext, x_tomato_actor: str | None) -> str:
    if x_tomato_actor and x_tomato_actor.strip():
        return x_tomato_actor.strip()[:128]
    return f"api_key:{auth.api_key.id}"


@router.post("/runs", response_model=EvaluationRunResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_evaluation_run(
    payload: EvaluationRunCreate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    runner: Annotated[EvaluationRunner, Depends(get_evaluation_runner)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> EvaluationRunResponse:
    """Validate and enqueue a background evaluation run through the central gateway."""
    return await service.create_and_start_run(
        session,
        runner=runner,
        team_id=auth.team.id,
        api_key_id=auth.api_key.id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
        execute_inline=False,
    )


@router.get("/runs", response_model=EvaluationRunListResponse)
async def list_evaluation_runs(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EvaluationRunListResponse:
    data = await service.list_runs(
        session, team_id=auth.team.id, page=page, page_size=page_size
    )
    return EvaluationRunListResponse(**data)


@router.get("/runs/{run_id}", response_model=EvaluationRunResponse)
async def get_evaluation_run(
    run_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
) -> EvaluationRunResponse:
    return await service.get_run(session, team_id=auth.team.id, run_id=run_id)


@router.post("/runs/{run_id}/cancel", response_model=EvaluationRunResponse)
async def cancel_evaluation_run(
    run_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    runner: Annotated[EvaluationRunner, Depends(get_evaluation_runner)],
) -> EvaluationRunResponse:
    if (getattr(auth.api_key, "role", "admin") or "admin") != "admin":
        raise ForbiddenError("Admin API key role is required to cancel evaluation runs.")
    return await service.cancel_run(
        session, runner=runner, team_id=auth.team.id, run_id=run_id
    )


@router.get("/runs/{run_id}/results", response_model=EvaluationResultsResponse)
async def list_evaluation_results(
    run_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> EvaluationResultsResponse:
    data = await service.list_results(
        session, team_id=auth.team.id, run_id=run_id, page=page, page_size=page_size
    )
    return EvaluationResultsResponse(**data)


@router.get("/runs/{run_id}/report", response_model=EvaluationReportResponse)
async def get_evaluation_report(
    run_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
) -> EvaluationReportResponse:
    return await service.build_report(session, team_id=auth.team.id, run_id=run_id)


@router.post(
    "/compare",
    response_model=EvaluationCompareResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_comparison(
    payload: EvaluationCompareCreate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[ComparisonService, Depends(get_comparison_service)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> EvaluationCompareResponse:
    return await service.create_comparison(
        session,
        team_id=auth.team.id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
    )


@router.get("/compare/{comparison_id}", response_model=EvaluationCompareResponse)
async def get_comparison(
    comparison_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[ComparisonService, Depends(get_comparison_service)],
) -> EvaluationCompareResponse:
    return await service.get_comparison(
        session, team_id=auth.team.id, comparison_id=comparison_id
    )
