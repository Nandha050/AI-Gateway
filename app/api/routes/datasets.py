from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_dataset_service,
    get_db_session,
)
from app.core.errors import ForbiddenError
from app.evaluations.dataset_service import DatasetService
from app.schemas.datasets import (
    DatasetCreate,
    DatasetDetailResponse,
    DatasetImportRequest,
    DatasetImportResponse,
    DatasetListResponse,
    DatasetResponse,
    DatasetUpdate,
    EvaluationCaseInput,
    EvaluationCaseResponse,
    EvaluationCaseUpdate,
)

router = APIRouter(prefix="/api/eval/datasets", tags=["Evaluation Datasets"])


def _actor_id(auth: AuthenticatedContext, x_tomato_actor: str | None) -> str:
    if x_tomato_actor and x_tomato_actor.strip():
        return x_tomato_actor.strip()[:128]
    return f"api_key:{auth.api_key.id}"


@router.post("", response_model=DatasetDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_dataset(
    payload: DatasetCreate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> DatasetDetailResponse:
    return await service.create_dataset(
        session,
        team_id=auth.team.id,
        payload=payload,
        actor_id=_actor_id(auth, x_tomato_actor),
    )


@router.get("", response_model=DatasetListResponse)
async def list_datasets(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DatasetListResponse:
    data = await service.list_datasets(
        session, team_id=auth.team.id, page=page, page_size=page_size
    )
    return DatasetListResponse(**data)


@router.get("/{dataset_id}", response_model=DatasetDetailResponse)
async def get_dataset(
    dataset_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> DatasetDetailResponse:
    return await service.get_dataset_detail(
        session, team_id=auth.team.id, dataset_id=dataset_id
    )


@router.put("/{dataset_id}", response_model=DatasetResponse)
async def update_dataset(
    dataset_id: uuid.UUID,
    payload: DatasetUpdate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> DatasetResponse:
    return await service.update_dataset(
        session, team_id=auth.team.id, dataset_id=dataset_id, payload=payload
    )


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(
    dataset_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> Response:
    if (getattr(auth.api_key, "role", "admin") or "admin") != "admin":
        raise ForbiddenError("Admin API key role is required to delete datasets.")
    await service.delete_dataset(session, team_id=auth.team.id, dataset_id=dataset_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{dataset_id}/duplicate",
    response_model=DatasetDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def duplicate_dataset(
    dataset_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
    name: str = "",
    x_tomato_actor: Annotated[str | None, Header(alias="X-Tomato-Actor")] = None,
) -> DatasetDetailResponse:
    return await service.duplicate_dataset(
        session,
        team_id=auth.team.id,
        dataset_id=dataset_id,
        new_name=name,
        actor_id=_actor_id(auth, x_tomato_actor),
    )


@router.post(
    "/{dataset_id}/cases",
    response_model=list[EvaluationCaseResponse],
    status_code=status.HTTP_201_CREATED,
)
async def add_dataset_cases(
    dataset_id: uuid.UUID,
    payload: EvaluationCaseInput | list[EvaluationCaseInput],
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> list[EvaluationCaseResponse]:
    cases = payload if isinstance(payload, list) else [payload]
    return await service.add_cases(
        session, team_id=auth.team.id, dataset_id=dataset_id, cases=cases
    )


@router.put("/{dataset_id}/cases/{case_id}", response_model=EvaluationCaseResponse)
async def update_dataset_case(
    dataset_id: uuid.UUID,
    case_id: uuid.UUID,
    payload: EvaluationCaseUpdate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> EvaluationCaseResponse:
    return await service.update_case(
        session,
        team_id=auth.team.id,
        dataset_id=dataset_id,
        case_id=case_id,
        payload=payload,
    )


@router.post("/{dataset_id}/import", response_model=DatasetImportResponse)
async def import_dataset_cases(
    dataset_id: uuid.UUID,
    payload: DatasetImportRequest,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> DatasetImportResponse:
    result = await service.import_cases(
        session,
        team_id=auth.team.id,
        dataset_id=dataset_id,
        fmt=payload.format,
        content=payload.content,
        replace_existing=payload.replace_existing,
    )
    return DatasetImportResponse(**result)


@router.get("/{dataset_id}/export")
async def export_dataset(
    dataset_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[DatasetService, Depends(get_dataset_service)],
    format: Annotated[str, Query(pattern=r"^(json|jsonl)$")] = "json",
) -> Response:
    content, media_type = await service.export_dataset(
        session, team_id=auth.team.id, dataset_id=dataset_id, fmt=format
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="dataset-{dataset_id}.{format}"'
        },
    )
