from __future__ import annotations

import re
from dataclasses import dataclass

# Verhoeff checksum tables used by UIDAI for 12-digit Aadhaar numbers.
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_valid(digits: str) -> bool:
    """Return True iff digit string passes the Verhoeff checksum."""
    if not digits.isdigit():
        return False
    checksum = 0
    for idx, ch in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[idx % 8][int(ch)]]
    return checksum == 0


@dataclass(frozen=True)
class PIIMatch:
    """Detected span without retaining the original sensitive value in logs."""

    category: str  # "EMAIL" | "PHONE" | "AADHAAR" | "PAN" | "NAME"
    start: int
    end: int
    placeholder: str


# 1:1 Devanagari-to-ASCII digit map so regex spans match original string indices exactly.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
)
_AADHAAR_RE = re.compile(
    r"(?<!\d)([2-9]\d{3}[\s\-]?\d{4}[\s\-]?\d{4})(?!\d)"
)
_PAN_RE = re.compile(
    r"\b([A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z])\b"
)
_PHONE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<!\w)(?:\+91[\s\-]?|91[\s\-]|0)?([6-9]\d{4}[\s\-]?\d{5})(?!\d)"),
    re.compile(r"(?<!\w)(\+\d{1,3}[\s\-]\(?\d{3}\)?[\s\-]\d{3}[\s\-]\d{4})(?!\d)"),
)
# Tightly scoped Hindi/Devanagari contextual name introductions (avoids ordinary sentences).
_DEV_WORD = r"[\u0900-\u097F]{2,}"
_HINDI_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"मेरा\s+नाम\s+({_DEV_WORD}(?:\s+{_DEV_WORD}){{0,2}})\s+(?:है|हैं)"),
    re.compile(rf"(?:पूरा\s+)?नाम\s*[:\-]\s*({_DEV_WORD}(?:\s+{_DEV_WORD}){{0,2}})"),
)


class PIIDetector:
    """Deterministic PII detector supporting English, Hinglish, and Hindi/Devanagari text.

    Supports ASCII and Devanagari digits (०–९) with Verhoeff checksum validation
    for Aadhaar numbers, plus contextual Hindi name introductions.
    """

    def detect(self, text: str) -> list[PIIMatch]:
        if not text:
            return []

        # Exact 1:1 length translation preserves original character offsets.
        normalized = text.translate(_DEVANAGARI_DIGITS)
        raw_matches: list[PIIMatch] = []

        for m in _EMAIL_RE.finditer(normalized):
            raw_matches.append(
                PIIMatch("EMAIL", m.start(), m.end(), "[REDACTED_EMAIL]")
            )

        for m in _PAN_RE.finditer(normalized):
            raw_matches.append(
                PIIMatch("PAN", m.start(1), m.end(1), "[REDACTED_PAN]")
            )

        for m in _AADHAAR_RE.finditer(normalized):
            digits = re.sub(r"[\s\-]", "", m.group(1))
            if len(digits) == 12 and digits[0] in "23456789" and verhoeff_valid(digits):
                raw_matches.append(
                    PIIMatch("AADHAAR", m.start(1), m.end(1), "[REDACTED_AADHAAR]")
                )

        for pattern in _PHONE_PATTERNS:
            for m in pattern.finditer(normalized):
                digits = re.sub(r"\D", "", m.group(0))
                if 10 <= len(digits) <= 15:
                    raw_matches.append(
                        PIIMatch("PHONE", m.start(), m.end(), "[REDACTED_PHONE]")
                    )

        for pattern in _HINDI_NAME_PATTERNS:
            for m in pattern.finditer(text):
                raw_matches.append(
                    PIIMatch("NAME", m.start(1), m.end(1), "[REDACTED_NAME]")
                )

        # Deduplicate overlapping spans, preferring longer / higher-priority matches.
        priority = {"EMAIL": 4, "PAN": 3, "AADHAAR": 3, "NAME": 2, "PHONE": 1}
        raw_matches.sort(
            key=lambda x: (-priority.get(x.category, 0), -(x.end - x.start), x.start)
        )
        accepted: list[PIIMatch] = []
        for candidate in raw_matches:
            if any(not (candidate.end <= existing.start or candidate.start >= existing.end) for existing in accepted):
                continue
            accepted.append(candidate)

        accepted.sort(key=lambda x: x.start)
        return accepted
