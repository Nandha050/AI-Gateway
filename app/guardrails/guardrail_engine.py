from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.core.errors import GuardrailViolationError
from app.guardrails.input_validator import InputValidator
from app.guardrails.output_validator import OutputCheckResult, OutputValidator
from app.guardrails.pii_redactor import PIIRedactor
from app.guardrails.topic_filter import RuleBasedTopicFilter, TopicClassifier
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse


@dataclass(frozen=True)
class EffectiveGuardrailPolicy:
    pii_detection_enabled: bool = True
    pii_action: str = "redact"  # "redact" | "block"
    blocked_topics: list[str] = field(default_factory=list)
    topic_filter_action: str = "block"  # "block" | "log_only"
    input_validation_enabled: bool = True
    output_validation_enabled: bool = True
    json_repair_enabled: bool = True
    max_repair_attempts: int = 1


@dataclass(frozen=True)
class AuditEventDraft:
    guardrail_type: str
    action: str
    rule_identifier: str
    detection_result: str


@dataclass(frozen=True)
class InputGuardrailResult:
    sanitized_request: ChatCompletionRequest
    had_pii: bool
    pii_redacted: bool
    pii_categories: list[str]
    audit_events: list[AuditEventDraft]


class GuardrailEngine:
    """Unified Phase 4 guardrail pipeline (input validation, PII, topics, output validation)."""

    def __init__(
        self,
        *,
        max_input_chars: int = 100_000,
        pii_redactor: PIIRedactor | None = None,
        topic_classifier: TopicClassifier | None = None,
        output_validator: OutputValidator | None = None,
    ) -> None:
        self._input_validator = InputValidator(max_input_chars=max_input_chars)
        self._pii_redactor = pii_redactor or PIIRedactor()
        self._topic_classifier = topic_classifier or RuleBasedTopicFilter()
        self._output_validator = output_validator or OutputValidator()

    def apply_input(
        self,
        request: ChatCompletionRequest,
        policy: EffectiveGuardrailPolicy,
    ) -> InputGuardrailResult:
        audit_events: list[AuditEventDraft] = []
        working_request = request

        if policy.input_validation_enabled:
            try:
                self._input_validator.validate(working_request)
            except GuardrailViolationError as exc:
                audit_events.append(
                    AuditEventDraft(
                        guardrail_type="input_validation",
                        action="block",
                        rule_identifier=exc.code or "input_validation",
                        detection_result=exc.message[:250],
                    )
                )
                raise _GuardrailBlockedInternal(exc, audit_events) from exc

        had_pii = False
        pii_redacted = False
        pii_categories: list[str] = []

        if policy.pii_detection_enabled:
            redaction = self._pii_redactor.redact_request(working_request)
            if redaction.match_count > 0:
                had_pii = True
                pii_categories = redaction.categories
                cats_str = ",".join(pii_categories)
                if policy.pii_action == "block":
                    err = GuardrailViolationError(
                        f"Request blocked by PII policy (detected: {cats_str}).",
                        code="pii_blocked",
                        rule=f"pii:{cats_str}",
                    )
                    audit_events.append(
                        AuditEventDraft(
                            guardrail_type="pii",
                            action="block",
                            rule_identifier=f"pii:{cats_str}",
                            detection_result=f"Blocked {redaction.match_count} PII item(s): {cats_str}",
                        )
                    )
                    raise _GuardrailBlockedInternal(err, audit_events)

                working_request = redaction.request
                pii_redacted = True
                audit_events.append(
                    AuditEventDraft(
                        guardrail_type="pii",
                        action="redact",
                        rule_identifier=f"pii:{cats_str}",
                        detection_result=f"Redacted {redaction.match_count} PII item(s): {cats_str}",
                    )
                )

        if policy.blocked_topics:
            user_text = "\n".join(
                msg.content or ""
                for msg in working_request.messages
                if msg.role == "user" and msg.content
            )
            match = self._topic_classifier.evaluate(user_text, policy.blocked_topics)
            if match.matched:
                rule_id = match.rule_identifier or "topic_rule"
                if policy.topic_filter_action == "block":
                    err = GuardrailViolationError(
                        "Request blocked by team topic policy.",
                        code="blocked_topic",
                        rule=rule_id,
                    )
                    audit_events.append(
                        AuditEventDraft(
                            guardrail_type="topic_filter",
                            action="block",
                            rule_identifier=rule_id,
                            detection_result=match.reason or "Blocked topic matched.",
                        )
                    )
                    raise _GuardrailBlockedInternal(err, audit_events)

                audit_events.append(
                    AuditEventDraft(
                        guardrail_type="topic_filter",
                        action="log_only",
                        rule_identifier=rule_id,
                        detection_result=match.reason or "Blocked topic matched (log only).",
                    )
                )

        return InputGuardrailResult(
            sanitized_request=working_request,
            had_pii=had_pii,
            pii_redacted=pii_redacted,
            pii_categories=pii_categories,
            audit_events=audit_events,
        )

    def check_output(
        self,
        request: ChatCompletionRequest,
        response: ChatCompletionResponse,
        policy: EffectiveGuardrailPolicy,
    ) -> OutputCheckResult:
        if not policy.output_validation_enabled:
            return OutputCheckResult(valid=True)
        return self._output_validator.validate(request, response)

    def test_sample(
        self,
        text: str,
        policy: EffectiveGuardrailPolicy,
    ) -> dict[str, object]:
        """Safe preview helper for POST /api/guardrails/test."""
        redaction = self._pii_redactor.redact_text(text) if policy.pii_detection_enabled else None
        topic_match = (
            self._topic_classifier.evaluate(
                redaction.text if redaction else text,
                policy.blocked_topics,
            )
            if policy.blocked_topics
            else None
        )
        return {
            "pii_detected": bool(redaction and redaction.match_count > 0),
            "pii_categories": redaction.categories if redaction else [],
            "redacted_text": redaction.text if redaction else text,
            "blocked_topic_matched": bool(topic_match and topic_match.matched),
            "blocked_topic_rule": topic_match.rule_identifier if (topic_match and topic_match.matched) else None,
        }


class _GuardrailBlockedInternal(Exception):
    """Internal wrapper carrying safe audit events alongside the public error."""

    def __init__(
        self,
        error: GuardrailViolationError,
        audit_events: list[AuditEventDraft],
    ) -> None:
        super().__init__(error.message)
        self.error = error
        self.audit_events = audit_events


def parse_blocked_topics(raw: str) -> list[str]:
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(item).strip() for item in data if str(item).strip()]
    except ValueError:
        pass
    return []
