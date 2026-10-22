"""Validation shared by dataset, alias, and workspace boundaries."""

import re
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


def name(value: Any, label: str = "name") -> str:
    """Validate a portable resource name without path or control characters."""
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValidationError(
            f"{label} must start with a letter and use 1-128 safe characters"
        )
    return value


def content_id(value: Any) -> str:
    """Require a lowercase SHA-256 identifier."""
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ValidationError("dataset id must be 64 lowercase hexadecimal characters")
    return value


def integer(value: Any, label: str, minimum: int = 0, maximum: int = 2**63 - 1) -> int:
    """Reject booleans and integer overflow at SQLite boundaries."""
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValidationError(f"{label} must be an integer in [{minimum}, {maximum}]")
    return value


def object_value(value: Any, label: str = "record") -> dict:
    """Require a JSON object with string keys, including all nested objects."""
    if not isinstance(value, dict):
        raise ValidationError(f"{label} must be an object")
    # Detect cycles before walking containers; JSON's encoder already tracks them.
    canonical_json(value)
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, dict):
            if any(not isinstance(key, str) for key in current):
                raise ValidationError(f"{label} contains a non-string object key")
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)
        elif current is not None and type(current) not in (str, bool, int, float):
            raise ValidationError(f"{label} contains a non-JSON value")
    return value
