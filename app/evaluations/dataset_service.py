from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import EvaluationValidationError, NotFoundError
from app.database.models import EvaluationCase, EvaluationDataset
from app.schemas.datasets import (
    DatasetCreate,
    DatasetDetailResponse,
    DatasetResponse,
    DatasetUpdate,
    EvaluationCaseInput,
    EvaluationCaseResponse,
    EvaluationCaseUpdate,
)


def _serialize_case(c: EvaluationCase) -> EvaluationCaseResponse:
    return EvaluationCaseResponse(
        id=c.id,
        dataset_id=c.dataset_id,
        case_number=c.case_number,
        input_data=json.loads(c.input_data or "{}"),
        expected_output=c.expected_output,
        evaluation_config=json.loads(c.evaluation_config or "{}"),
        metadata=json.loads(c.metadata_json or "{}"),
        created_at=c.created_at,
    )


def _build_eval_config(case: EvaluationCaseInput) -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    if case.evaluation_type:
        cfg["evaluation_type"] = case.evaluation_type
    if case.expected_keywords:
        cfg["expected_keywords"] = [str(k) for k in case.expected_keywords if str(k).strip()]
    if case.json_schema is not None:
        cfg["json_schema"] = case.json_schema
    if case.criteria:
        cfg["criteria"] = case.criteria
    return cfg


class DatasetService:
    """Team-isolated evaluation dataset management with safe JSON/JSONL import & export."""

    def __init__(self, *, max_upload_bytes: int = 5_242_880, max_rows: int = 1000) -> None:
        self._max_upload_bytes = max_upload_bytes
        self._max_rows = max_rows

    async def get_dataset_row(
        self, session: AsyncSession, team_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> EvaluationDataset:
        ds = (
            await session.execute(
                select(EvaluationDataset).where(
                    EvaluationDataset.id == dataset_id,
                    EvaluationDataset.team_id == team_id,
                )
            )
        ).scalar_one_or_none()
        if ds is None:
            raise NotFoundError(
                f"Evaluation dataset '{dataset_id}' not found for this team.",
                code="dataset_not_found",
            )
        return ds

    async def _count_cases(self, session: AsyncSession, dataset_id: uuid.UUID) -> int:
        return int(
            (
                await session.execute(
                    select(func.count(EvaluationCase.id)).where(
                        EvaluationCase.dataset_id == dataset_id
                    )
                )
            ).scalar_one()
            or 0
        )

    async def _to_response(self, session: AsyncSession, ds: EvaluationDataset) -> DatasetResponse:
        return DatasetResponse(
            id=ds.id,
            team_id=ds.team_id,
            name=ds.name,
            description=ds.description,
            dataset_version=ds.dataset_version,
            case_count=await self._count_cases(session, ds.id),
            created_by=ds.created_by,
            created_at=ds.created_at,
            updated_at=ds.updated_at,
        )

    async def create_dataset(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        payload: DatasetCreate,
        actor_id: str,
    ) -> DatasetDetailResponse:
        if len(payload.cases) > self._max_rows:
            raise EvaluationValidationError(
                f"Dataset cannot exceed {self._max_rows} test cases.",
                code="dataset_row_limit_exceeded",
                param="cases",
            )
        ds = EvaluationDataset(
            team_id=team_id,
            name=payload.name.strip(),
            description=payload.description,
            dataset_version=1,
            created_by=actor_id,
        )
        session.add(ds)
        await session.flush()

        cases: list[EvaluationCase] = []
        for idx, item in enumerate(payload.cases, start=1):
            c = EvaluationCase(
                dataset_id=ds.id,
                case_number=idx,
                input_data=json.dumps(item.input),
                expected_output=item.expected_output,
                evaluation_config=json.dumps(_build_eval_config(item)),
                metadata_json=json.dumps(item.metadata),
            )
            session.add(c)
            cases.append(c)

        await session.commit()
        await session.refresh(ds)
        for c in cases:
            await session.refresh(c)
        return DatasetDetailResponse(
            id=ds.id,
            team_id=ds.team_id,
            name=ds.name,
            description=ds.description,
            dataset_version=ds.dataset_version,
            case_count=len(cases),
            created_by=ds.created_by,
            created_at=ds.created_at,
            updated_at=ds.updated_at,
            cases=[_serialize_case(c) for c in cases],
        )

    async def list_datasets(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        filters = [EvaluationDataset.team_id == team_id]
        total = int(
            (await session.execute(select(func.count(EvaluationDataset.id)).where(*filters))).scalar_one()
            or 0
        )
        rows = (
            await session.execute(
                select(EvaluationDataset)
                .where(*filters)
                .order_by(EvaluationDataset.updated_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        items = [await self._to_response(session, r) for r in rows]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, math.ceil(total / page_size)) if total else 1,
        }

    async def get_dataset_detail(
        self, session: AsyncSession, *, team_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> DatasetDetailResponse:
        ds = await self.get_dataset_row(session, team_id, dataset_id)
        cases = (
            await session.execute(
                select(EvaluationCase)
                .where(EvaluationCase.dataset_id == ds.id)
                .order_by(EvaluationCase.case_number.asc())
            )
        ).scalars().all()
        return DatasetDetailResponse(
            id=ds.id,
            team_id=ds.team_id,
            name=ds.name,
            description=ds.description,
            dataset_version=ds.dataset_version,
            case_count=len(cases),
            created_by=ds.created_by,
            created_at=ds.created_at,
            updated_at=ds.updated_at,
            cases=[_serialize_case(c) for c in cases],
        )

    async def update_dataset(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: DatasetUpdate,
    ) -> DatasetResponse:
        ds = await self.get_dataset_row(session, team_id, dataset_id)
        if payload.name is not None:
            ds.name = payload.name.strip()
        if payload.description is not None:
            ds.description = payload.description
        ds.updated_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(ds)
        return await self._to_response(session, ds)

    async def delete_dataset(
        self, session: AsyncSession, *, team_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> None:
        ds = await self.get_dataset_row(session, team_id, dataset_id)
        await session.delete(ds)
        await session.commit()

    async def add_cases(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        dataset_id: uuid.UUID,
        cases: list[EvaluationCaseInput],
    ) -> list[EvaluationCaseResponse]:
        ds = await self.get_dataset_row(session, team_id, dataset_id)
        existing_count = await self._count_cases(session, ds.id)
        if existing_count + len(cases) > self._max_rows:
            raise EvaluationValidationError(
                f"Adding {len(cases)} case(s) would exceed the limit of {self._max_rows} rows.",
                code="dataset_row_limit_exceeded",
            )
        max_num = (
            await session.execute(
                select(func.max(EvaluationCase.case_number)).where(
                    EvaluationCase.dataset_id == ds.id
                )
            )
        ).scalar_one_or_none()
        next_num = int(max_num or 0) + 1

        created: list[EvaluationCase] = []
        for offset, item in enumerate(cases):
            c = EvaluationCase(
                dataset_id=ds.id,
                case_number=next_num + offset,
                input_data=json.dumps(item.input),
                expected_output=item.expected_output,
                evaluation_config=json.dumps(_build_eval_config(item)),
                metadata_json=json.dumps(item.metadata),
            )
            session.add(c)
            created.append(c)

        ds.dataset_version += 1
        ds.updated_at = datetime.now(timezone.utc)
        await session.commit()
        for c in created:
            await session.refresh(c)
        return [_serialize_case(c) for c in created]

    async def update_case(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        dataset_id: uuid.UUID,
        case_id: uuid.UUID,
        payload: EvaluationCaseUpdate,
    ) -> EvaluationCaseResponse:
        ds = await self.get_dataset_row(session, team_id, dataset_id)
        case = (
            await session.execute(
                select(EvaluationCase).where(
                    EvaluationCase.id == case_id,
                    EvaluationCase.dataset_id == ds.id,
                )
            )
        ).scalar_one_or_none()
        if case is None:
            raise NotFoundError(f"Case '{case_id}' not found in dataset.", code="case_not_found")
        if payload.input is not None:
            case.input_data = json.dumps(payload.input)
        if payload.expected_output is not None:
            case.expected_output = payload.expected_output
        cfg = json.loads(case.evaluation_config or "{}")
        if payload.evaluation_type is not None:
            cfg["evaluation_type"] = payload.evaluation_type
        if payload.expected_keywords is not None:
            cfg["expected_keywords"] = payload.expected_keywords
        if payload.json_schema is not None:
            cfg["json_schema"] = payload.json_schema
        if payload.criteria is not None:
            cfg["criteria"] = payload.criteria
        case.evaluation_config = json.dumps(cfg)
        if payload.metadata is not None:
            case.metadata_json = json.dumps(payload.metadata)

        ds.dataset_version += 1
        ds.updated_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(case)
        return _serialize_case(case)

    async def duplicate_dataset(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        dataset_id: uuid.UUID,
        new_name: str,
        actor_id: str,
    ) -> DatasetDetailResponse:
        detail = await self.get_dataset_detail(session, team_id=team_id, dataset_id=dataset_id)
        cases = [
            EvaluationCaseInput(
                input=c.input_data,
                expected_output=c.expected_output,
                evaluation_type=c.evaluation_config.get("evaluation_type"),
                expected_keywords=c.evaluation_config.get("expected_keywords") or [],
                json_schema=c.evaluation_config.get("json_schema"),
                criteria=c.evaluation_config.get("criteria"),
                metadata=c.metadata,
            )
            for c in detail.cases
        ]
        return await self.create_dataset(
            session,
            team_id=team_id,
            payload=DatasetCreate(
                name=new_name.strip() or f"{detail.name} (Copy)",
                description=detail.description,
                cases=cases,
            ),
            actor_id=actor_id,
        )

    def parse_import_payload(self, *, fmt: str, content: str) -> list[EvaluationCaseInput]:
        size_bytes = len(content.encode("utf-8"))
        if size_bytes > self._max_upload_bytes:
            raise EvaluationValidationError(
                f"Import file size ({size_bytes} bytes) exceeds limit ({self._max_upload_bytes} bytes).",
                code="import_size_limit_exceeded",
                param="content",
            )

        raw_rows: list[Any]
        if fmt == "json":
            try:
                parsed = json.loads(content)
            except ValueError as exc:
                raise EvaluationValidationError(
                    f"Invalid JSON dataset import: {exc}",
                    code="invalid_import_format",
                    param="content",
                ) from exc
            if isinstance(parsed, dict) and isinstance(parsed.get("cases"), list):
                raw_rows = parsed["cases"]
            elif isinstance(parsed, list):
                raw_rows = parsed
            else:
                raise EvaluationValidationError(
                    "JSON import must be an array of case objects or an object with a 'cases' array.",
                    code="invalid_import_format",
                    param="content",
                )
        elif fmt == "jsonl":
            raw_rows = []
            for lineno, line in enumerate(content.splitlines(), start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    raw_rows.append(json.loads(stripped))
                except ValueError as exc:
                    raise EvaluationValidationError(
                        f"Invalid JSONL at line {lineno}: {exc}",
                        code="invalid_import_format",
                        param="content",
                    ) from exc
        else:
            raise EvaluationValidationError(
                f"Unsupported import format '{fmt}'. Use 'json' or 'jsonl'.",
                code="invalid_import_format",
            )

        if not raw_rows:
            raise EvaluationValidationError(
                "Import contains zero evaluation cases.",
                code="empty_import",
            )
        if len(raw_rows) > self._max_rows:
            raise EvaluationValidationError(
                f"Import contains {len(raw_rows)} rows, exceeding limit of {self._max_rows}.",
                code="dataset_row_limit_exceeded",
            )

        validated: list[EvaluationCaseInput] = []
        for idx, row in enumerate(raw_rows, start=1):
            if not isinstance(row, dict):
                raise EvaluationValidationError(
                    f"Row {idx} must be a JSON object.",
                    code="invalid_import_row",
                )
            try:
                validated.append(EvaluationCaseInput.model_validate(row))
            except Exception as exc:
                raise EvaluationValidationError(
                    f"Invalid evaluation case at row {idx}: {exc}",
                    code="invalid_import_row",
                ) from exc
        return validated

    async def import_cases(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        dataset_id: uuid.UUID,
        fmt: str,
        content: str,
        replace_existing: bool = False,
    ) -> dict[str, Any]:
        ds = await self.get_dataset_row(session, team_id, dataset_id)
        parsed_cases = self.parse_import_payload(fmt=fmt, content=content)

        if replace_existing:
            await session.execute(
                delete(EvaluationCase).where(EvaluationCase.dataset_id == ds.id)
            )
            start_num = 1
        else:
            existing_count = await self._count_cases(session, ds.id)
            if existing_count + len(parsed_cases) > self._max_rows:
                raise EvaluationValidationError(
                    f"Import would exceed maximum row count of {self._max_rows}.",
                    code="dataset_row_limit_exceeded",
                )
            max_num = (
                await session.execute(
                    select(func.max(EvaluationCase.case_number)).where(
                        EvaluationCase.dataset_id == ds.id
                    )
                )
            ).scalar_one_or_none()
            start_num = int(max_num or 0) + 1

        for offset, item in enumerate(parsed_cases):
            session.add(
                EvaluationCase(
                    dataset_id=ds.id,
                    case_number=start_num + offset,
                    input_data=json.dumps(item.input),
                    expected_output=item.expected_output,
                    evaluation_config=json.dumps(_build_eval_config(item)),
                    metadata_json=json.dumps(item.metadata),
                )
            )

        ds.dataset_version += 1
        ds.updated_at = datetime.now(timezone.utc)
        await session.commit()
        total = await self._count_cases(session, ds.id)
        return {
            "dataset_id": ds.id,
            "dataset_version": ds.dataset_version,
            "imported_count": len(parsed_cases),
            "total_case_count": total,
        }

    async def export_dataset(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        dataset_id: uuid.UUID,
        fmt: str = "json",
    ) -> tuple[str, str]:
        detail = await self.get_dataset_detail(session, team_id=team_id, dataset_id=dataset_id)
        rows = [
            {
                "case_number": c.case_number,
                "input": c.input_data,
                "expected_output": c.expected_output,
                "evaluation_type": c.evaluation_config.get("evaluation_type"),
                "expected_keywords": c.evaluation_config.get("expected_keywords", []),
                "json_schema": c.evaluation_config.get("json_schema"),
                "criteria": c.evaluation_config.get("criteria"),
                "metadata": c.metadata,
            }
            for c in detail.cases
        ]
        if fmt == "jsonl":
            return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows), "application/x-ndjson"
        payload = {
            "id": str(detail.id),
            "name": detail.name,
            "description": detail.description,
            "dataset_version": detail.dataset_version,
            "cases": rows,
        }
        return json.dumps(payload, indent=2, ensure_ascii=False), "application/json"
