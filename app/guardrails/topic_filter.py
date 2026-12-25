from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class TopicMatch:
    matched: bool
    rule_identifier: str | None = None
    reason: str | None = None


class TopicClassifier(ABC):
    """Extensible interface for blocked-topic detection."""

    @abstractmethod
    def evaluate(self, text: str, blocked_topics: list[str]) -> TopicMatch: ...


class RuleBasedTopicFilter(TopicClassifier):
    """Deterministic word-boundary phrase and regex topic filter.

    This is a rule-based filter (not a semantic LLM safety classifier).
    Entries prefixed with 're:' are evaluated as case-insensitive regex patterns.
    Plain entries match whole-word/phrase boundaries to prevent naive substring
    false positives (e.g. 'gambling' won't match unrelated words containing 'gam').
    """

    def evaluate(self, text: str, blocked_topics: list[str]) -> TopicMatch:
        if not text or not blocked_topics:
            return TopicMatch(matched=False)

        for idx, raw_rule in enumerate(blocked_topics):
            rule = raw_rule.strip()
            if not rule:
                continue
            rule_id = f"topic_rule_{idx + 1}:{rule[:40]}"
            if rule.lower().startswith("re:"):
                pattern_str = rule[3:].strip()
                if not pattern_str:
                    continue
                try:
                    if re.search(pattern_str, text, re.IGNORECASE):
                        return TopicMatch(
                            matched=True,
                            rule_identifier=rule_id,
                            reason=f"Matched blocked topic pattern #{idx + 1}.",
                        )
                except re.error:
                    continue
            else:
                escaped = re.escape(rule)
                pattern = re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)
                if pattern.search(text):
                    return TopicMatch(
                        matched=True,
                        rule_identifier=rule_id,
                        reason=f"Matched blocked topic policy '{rule}'.",
                    )

        return TopicMatch(matched=False)
