from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

SECRET_PATTERNS = [
    re.compile(
        r"(?i)\b(token|secret|password|api[_-]?key)(\s*[:=]\s*)"
        r"(?:['\"][^'\"]*['\"]|[^\s,'\"}]+)"
    ),
    re.compile(r"(?i)authorization:\s*bearer\s+[a-z0-9._~+/=-]+"),
]
PRIVATE_KEYS = {"credentials", "token", "secret", "password", "api_key", "page_id", "url"}


def canonicalize_prd_text(text: str) -> str:
    normalized_newlines = text.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", normalized_newlines)


def canonical_prd_bytes(text: str) -> bytes:
    return canonicalize_prd_text(text).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def hash_prd_text(text: str) -> str:
    return sha256_bytes(canonical_prd_bytes(text))


def redact_text(text: str, private_values: set[str] | None = None) -> str:
    redacted = text
    for value in sorted(private_values or set(), key=len, reverse=True):
        if value:
            redacted = redacted.replace(value, "[REDACTED]")
    for pattern in SECRET_PATTERNS:
        redacted = pattern.sub(
            _redact_secret_match,
            redacted,
        )
    return redacted


def redact_payload(payload: Any, private_values: set[str] | None = None) -> Any:
    if isinstance(payload, str):
        return redact_text(payload, private_values)
    if isinstance(payload, list):
        return [redact_payload(item, private_values) for item in payload]
    if isinstance(payload, tuple):
        return tuple(redact_payload(item, private_values) for item in payload)
    if isinstance(payload, Mapping):
        redacted: dict[Any, Any] = {}
        for key, value in payload.items():
            key_text = str(key).lower()
            if key_text in PRIVATE_KEYS:
                redacted[key] = "[REDACTED]"
            else:
                redacted[key] = redact_payload(value, private_values)
        return redacted
    return payload


def _redact_secret_match(match: re.Match[str]) -> str:
    if match.lastindex and match.lastindex >= 2:
        return match.group(1) + ": [REDACTED]"
    return match.group(0).split(":", 1)[0] + ": [REDACTED]"
