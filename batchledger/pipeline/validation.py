"""Input contracts for JSON state, identifiers and injected timestamps."""

import math
import re
from typing import Any

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import ValidationError


def identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_.-]{0,63}", value
    ):
        raise ValidationError(
            f"{label} must be a portable identifier of 1..64 characters"
        )
    return value


def timestamp(value: Any) -> float:
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValidationError("timestamp must be a finite nonnegative number")
    return float(value)


def positive_integer(value: Any, label: str, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValidationError(f"{label} must be an integer between 1 and {maximum}")
    return value


def json_object(value: Any, label: str, max_bytes: int = 262_144) -> str:
    """Validate and serialize a finite JSON object with bounded nesting and size."""
    if not isinstance(value, dict):
        raise ValidationError(f"{label} must be an object")
    pending = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 64:
            raise ValidationError(f"{label} exceeds nesting limit")
        if isinstance(item, dict):
            if any(not isinstance(key, str) for key in item):
                raise ValidationError(f"{label} object keys must be strings")
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
        elif item is not None and type(item) not in (str, bool, int, float):
            raise ValidationError(f"{label} contains a non-JSON value")
    try:
        encoded = canonical_json(value)
        if len(encoded.encode("utf-8")) > max_bytes:
            raise ValidationError(f"{label} exceeds byte limit")
        parse_json(encoded)
    except (UnicodeError, RecursionError) as exc:
        raise ValidationError(f"{label} contains invalid Unicode or nesting") from exc
    return encoded


def closed_shape(
    value: dict, allowed: set[str], required: set[str], label: str
) -> None:
    if set(value) - allowed:
        raise ValidationError(f"{label} contains unknown fields")
    if required - set(value):
        raise ValidationError(f"{label} is missing required fields")
