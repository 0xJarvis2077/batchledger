"""Small strict validators for the declarative transformation language."""

from collections.abc import Mapping
from typing import Any

from batchledger.errors import ValidationError


def object_value(value: Any, label: str) -> dict[str, Any]:
    """Require a mapping with string keys, returning a shallow independent copy."""
    if not isinstance(value, Mapping) or any(not isinstance(k, str) for k in value):
        raise ValidationError(f"{label} must be an object with string keys")
    return dict(value)


def keys(value: dict, required: set[str], optional: set[str], label: str) -> None:
    """Reject misspelled options instead of silently ignoring them."""
    missing = required - value.keys()
    extra = value.keys() - required - optional
    if missing or extra:
        raise ValidationError(
            f"{label}: missing keys {sorted(missing)}, unknown keys {sorted(extra)}"
        )


def field(value: Any, label: str = "field") -> str:
    """Fields are literal top-level names, never dotted paths or expressions."""
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValidationError(f"{label} must be a nonempty string of at most 256 chars")
    if any(ord(char) < 32 for char in value):
        raise ValidationError(f"{label} must not contain control characters")
    return value


def field_list(
    value: Any, label: str = "fields", allow_empty: bool = False
) -> list[str]:
    """Validate an ordered set of field names."""
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ValidationError(f"{label} must be a nonempty list")
    result = [field(item, label) for item in value]
    if len(result) != len(set(result)):
        raise ValidationError(f"{label} must not contain duplicates")
    return result


def choice(value: Any, choices: set[str], label: str) -> str:
    """Validate an explicit policy name."""
    if not isinstance(value, str) or value not in choices:
        raise ValidationError(f"{label} must be one of {sorted(choices)}")
    return value


def positive_int(value: Any, label: str, maximum: int) -> int:
    """Booleans are not accepted as resource limits."""
    if type(value) is not int or value < 1 or value > maximum:
        raise ValidationError(f"{label} must be an integer from 1 to {maximum}")
    return value
