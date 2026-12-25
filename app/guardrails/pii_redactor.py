from __future__ import annotations

from dataclasses import dataclass

from app.guardrails.pii_detector import PIIDetector
from app.schemas.chat import ChatCompletionRequest, ChatMessage


@dataclass(frozen=True)
class RedactionResult:
    text: str
    categories: list[str]
    match_count: int


@dataclass(frozen=True)
class RequestRedactionResult:
    request: ChatCompletionRequest
    categories: list[str]
    match_count: int


class PIIRedactor:
    """Applies deterministic PII redaction across messages without logging values."""

    def __init__(self, detector: PIIDetector | None = None) -> None:
        self._detector = detector or PIIDetector()

    def redact_text(self, text: str) -> RedactionResult:
        matches = self._detector.detect(text)
        if not matches:
            return RedactionResult(text=text, categories=[], match_count=0)

        redacted = text
        for match in sorted(matches, key=lambda m: m.start, reverse=True):
            redacted = f"{redacted[:match.start]}{match.placeholder}{redacted[match.end:]}"

        categories = sorted({m.category for m in matches})
        return RedactionResult(
            text=redacted,
            categories=categories,
            match_count=len(matches),
        )

    def redact_request(self, request: ChatCompletionRequest) -> RequestRedactionResult:
        updated_messages: list[ChatMessage] = []
        found_categories: set[str] = set()
        total_matches = 0

        for msg in request.messages:
            if msg.content is None:
                updated_messages.append(msg)
                continue
            res = self.redact_text(msg.content)
            if res.match_count > 0:
                found_categories.update(res.categories)
                total_matches += res.match_count
                updated_messages.append(msg.model_copy(update={"content": res.text}))
            else:
                updated_messages.append(msg)

        if total_matches == 0:
            return RequestRedactionResult(
                request=request,
                categories=[],
                match_count=0,
            )

        return RequestRedactionResult(
            request=request.model_copy(update={"messages": updated_messages}),
            categories=sorted(found_categories),
            match_count=total_matches,
        )
