"""Strict primitive validation shared by specification parsers."""

import math
from typing import Any

from batchledger.errors import ValidationError


def object_value(value: Any, label: str) -> dict[str, Any]:
    """Require an ordinary JSON object with string keys."""
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValidationError(f"{label} must be an object with string keys")
    return value


def check_keys(value: dict[str, Any], allowed: set[str], label: str) -> None:
    """Fail closed on misspelled or unsupported configuration options."""
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValidationError(f"{label}: unknown options: {', '.join(unknown)}")


def text(value: Any, label: str, *, maximum: int = 256) -> str:
    """Require a nonempty bounded name; whitespace is not normalized."""
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValidationError(f"{label} must be a nonempty string <= {maximum} chars")
    if any(ord(char) < 32 for char in value):
        raise ValidationError(f"{label} cannot contain control characters")
    return value


def integer(value: Any, label: str, *, minimum: int = 0) -> int:
    """Require integers, rejecting bool despite Python's subclass relationship."""
    if type(value) is not int or value < minimum:
        raise ValidationError(f"{label} must be an integer >= {minimum}")
    return value


def number(value: Any, label: str) -> int | float:
    """Require finite numeric bounds without coercion."""
    if type(value) not in (int, float):
        raise ValidationError(f"{label} must be a finite number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValidationError(f"{label} must be a finite number")
    return value


def boolean(value: Any, label: str) -> bool:
    if type(value) is not bool:
        raise ValidationError(f"{label} must be a boolean")
    return value


def names(value: Any, label: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    """Read an ordered, unique array of literal top-level field names."""
    if not isinstance(value, list) or (not allow_empty and not value):
        raise ValidationError(f"{label} must be a nonempty array of field names")
    result = tuple(text(item, label) for item in value)
    if len(result) != len(set(result)):
        raise ValidationError(f"{label} contains duplicate field names")
    return result
