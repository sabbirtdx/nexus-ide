"""Shared helpers for time, JSON, identifiers, and secret redaction."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\b(?:bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd)\s*[:=]\s*[\"']?([^\s\"'&,;]{6,})"),
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def json_loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def mask_secret(secret: str, visible: int = 4) -> str:
    """Return a display hint that never reveals the full secret."""
    cleaned = secret.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= visible + 4:
        return "•" * 8
    return f"{'•' * 8}{cleaned[-visible:]}"


def redact_text(text: str, known_secrets: tuple[str, ...] | list[str] = ()) -> str:
    """Remove credentials from free text before it is stored in logs or returned."""
    if not text:
        return text
    redacted = text
    for secret in known_secrets:
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, "[REDACTED]")
    for pattern in SECRET_PATTERNS:
        if pattern.groups >= 2:
            redacted = pattern.sub(lambda match: f"{match.group(1)}=[REDACTED]", redacted)
        else:
            redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def estimate_tokens(text: str) -> int:
    """Rough token estimate used only when a provider reports no usage."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def extract_json_object(text: str) -> tuple[dict[str, Any] | None, str]:
    """Parse a JSON object from a model response, tolerating code fences.

    Returns (object, error). ``error`` is non-empty when parsing failed.
    """
    if not text:
        return None, "The model returned an empty response."
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2:
            body = lines[1:]
            if body and body[-1].strip().startswith("```"):
                body = body[:-1]
            stripped = "\n".join(body).strip()
    candidates = [stripped]
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        candidates.append(stripped[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed, ""
    return None, "The model response was not a valid JSON object."
