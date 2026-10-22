"""Canonical, finite JSON encoding at persistent identity boundaries."""

import hashlib
import json
import math
from typing import Any

from batchledger.errors import ValidationError


def canonical_json(value: Any) -> str:
    """Encode without whitespace, non-finite numbers, or unordered object keys."""
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        encoded.encode("utf-8")
        return encoded
    except UnicodeError as exc:
        raise ValidationError("Value contains invalid Unicode") from exc
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValidationError(f"Value is not finite JSON: {exc}") from exc


def parse_json(text: str) -> Any:
    """Reject duplicate object keys and nonstandard NaN/Infinity literals."""

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise ValidationError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def constant(value: str) -> None:
        raise ValidationError(f"Non-finite JSON constant: {value}")

    def number(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValidationError("JSON number overflows finite numeric range")
        return parsed

    try:
        return json.loads(
            text, object_pairs_hook=pairs, parse_constant=constant, parse_float=number
        )
    except (ValueError, RecursionError) as exc:
        raise ValidationError(f"Invalid JSON: {exc}") from exc


def digest(value: Any) -> str:
    """Hash canonical UTF-8 JSON."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
