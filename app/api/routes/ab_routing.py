from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import AuthenticatedContext, get_authenticated_context, get_db_session
from app.routing.ab_router import ABRoutingService

router = APIRouter(prefix="/api/ab", tags=["A/B Routing"])
_ab_service = ABRoutingService()


class ABExperimentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    variant_a_provider: str = Field(..., min_length=1, max_length=64)
    variant_a_model: str = Field(..., min_length=1, max_length=128)
    variant_b_provider: str = Field(..., min_length=1, max_length=64)
    variant_b_model: str = Field(..., min_length=1, max_length=128)
    traffic_split_percent: int = Field(default=50, ge=0, le=100)


class ABStatusUpdate(BaseModel):
    status: Literal["active", "paused", "completed"]


def _serialize(exp: Any) -> dict[str, Any]:
    return {
        "id": str(exp.id),
        "team_id": str(exp.team_id),
        "name": exp.name,
        "variant_a_provider": exp.variant_a_provider,
        "variant_a_model": exp.variant_a_model,
        "variant_b_provider": exp.variant_b_provider,
        "variant_b_model": exp.variant_b_model,
        "traffic_split_percent": exp.traffic_split_percent,
        "status": exp.status,
        "created_at": exp.created_at.isoformat(),
        "updated_at": exp.updated_at.isoformat(),
    }


@router.post("/experiments", status_code=status.HTTP_201_CREATED)
async def create_ab_experiment(
    payload: ABExperimentCreate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    exp = await _ab_service.create_experiment(
        session,
        team_id=auth.team.id,
        **payload.model_dump(),
    )
    return _serialize(exp)


@router.get("/experiments")
async def list_ab_experiments(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    exps = await _ab_service.list_experiments(session, team_id=auth.team.id)
    return {"experiments": [_serialize(e) for e in exps], "total": len(exps)}


@router.get("/experiments/{experiment_id}/metrics")
async def get_ab_experiment_metrics(
    experiment_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    return await _ab_service.get_metrics(
        session,
        team_id=auth.team.id,
        experiment_id=experiment_id,
    )


@router.post("/experiments/{experiment_id}/status")
async def update_ab_experiment_status(
    experiment_id: uuid.UUID,
    payload: ABStatusUpdate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    exp = await _ab_service.update_status(
        session,
        team_id=auth.team.id,
        experiment_id=experiment_id,
        status=payload.status,
    )
    return _serialize(exp)
