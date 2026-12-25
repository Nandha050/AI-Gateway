from __future__ import annotations

import json
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import GuardrailAuditLog, GuardrailPolicy
from app.guardrails.guardrail_engine import (
    AuditEventDraft,
    EffectiveGuardrailPolicy,
    parse_blocked_topics,
)


class GuardrailAuditService:
    """Manages team guardrail policies and PII-free audit event persistence."""

    async def get_effective_policy(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
    ) -> EffectiveGuardrailPolicy:
        row = (
            await session.execute(
                select(GuardrailPolicy).where(GuardrailPolicy.team_id == team_id)
            )
        ).scalar_one_or_none()
        if row is None:
            return EffectiveGuardrailPolicy()
        return EffectiveGuardrailPolicy(
            pii_detection_enabled=row.pii_detection_enabled,
            pii_action=row.pii_action,
            blocked_topics=parse_blocked_topics(row.blocked_topics),
            topic_filter_action=row.topic_filter_action,
            input_validation_enabled=row.input_validation_enabled,
            output_validation_enabled=row.output_validation_enabled,
            json_repair_enabled=row.json_repair_enabled,
            max_repair_attempts=row.max_repair_attempts,
        )

    async def upsert_policy(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
        *,
        pii_detection_enabled: bool,
        pii_action: str,
        blocked_topics: list[str],
        topic_filter_action: str,
        input_validation_enabled: bool,
        output_validation_enabled: bool,
        json_repair_enabled: bool,
        max_repair_attempts: int,
    ) -> GuardrailPolicy:
        row = (
            await session.execute(
                select(GuardrailPolicy).where(GuardrailPolicy.team_id == team_id)
            )
        ).scalar_one_or_none()
        topics_json = json.dumps([t.strip() for t in blocked_topics if t.strip()])

        if row is not None:
            row.pii_detection_enabled = pii_detection_enabled
            row.pii_action = pii_action
            row.blocked_topics = topics_json
            row.topic_filter_action = topic_filter_action
            row.input_validation_enabled = input_validation_enabled
            row.output_validation_enabled = output_validation_enabled
            row.json_repair_enabled = json_repair_enabled
            row.max_repair_attempts = min(max(0, max_repair_attempts), 1)
            await session.commit()
            await session.refresh(row)
            return row

        row = GuardrailPolicy(
            team_id=team_id,
            pii_detection_enabled=pii_detection_enabled,
            pii_action=pii_action,
            blocked_topics=topics_json,
            topic_filter_action=topic_filter_action,
            input_validation_enabled=input_validation_enabled,
            output_validation_enabled=output_validation_enabled,
            json_repair_enabled=json_repair_enabled,
            max_repair_attempts=min(max(0, max_repair_attempts), 1),
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row

    async def record_events(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        request_id: str,
        events: list[AuditEventDraft],
    ) -> None:
        if not events:
            return
        for event in events:
            session.add(
                GuardrailAuditLog(
                    request_id=request_id,
                    team_id=team_id,
                    guardrail_type=event.guardrail_type,
                    action=event.action,
                    rule_identifier=event.rule_identifier[:128],
                    detection_result=event.detection_result[:255],
                )
            )
        await session.commit()

    async def get_stats(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
    ) -> dict[str, object]:
        total = int(
            (
                await session.execute(
                    select(func.count(GuardrailAuditLog.id)).where(
                        GuardrailAuditLog.team_id == team_id
                    )
                )
            ).scalar_one()
            or 0
        )
        by_type = (
            await session.execute(
                select(GuardrailAuditLog.guardrail_type, func.count(GuardrailAuditLog.id))
                .where(GuardrailAuditLog.team_id == team_id)
                .group_by(GuardrailAuditLog.guardrail_type)
            )
        ).all()
        by_action = (
            await session.execute(
                select(GuardrailAuditLog.action, func.count(GuardrailAuditLog.id))
                .where(GuardrailAuditLog.team_id == team_id)
                .group_by(GuardrailAuditLog.action)
            )
        ).all()
        return {
            "total_events": total,
            "by_type": {str(k): int(v) for k, v in by_type},
            "by_action": {str(k): int(v) for k, v in by_action},
        }
