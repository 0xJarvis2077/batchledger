"""JSON type identity and strict equality without bool/number confusion."""

import math
from typing import Any

from batchledger.codec import canonical_json


def json_type(value: Any) -> str:
    """Return the JSON type, preserving integer as a number subtype."""
    if value is None:
        return "null"
    if type(value) is bool:
        return "boolean"
    if type(value) is int:
        return "integer"
    if type(value) is float and math.isfinite(value):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "invalid"


def matches_type(value: Any, expected: str) -> bool:
    """Numbers include integers but never booleans or numeric strings."""
    actual = json_type(value)
    return actual == expected or (expected == "number" and actual == "integer")


def equal_values(left: Any, right: Any) -> bool:
    """Use canonical JSON equality, not Python's True == 1 equality."""
    return canonical_json(left) == canonical_json(right)
