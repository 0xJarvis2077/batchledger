"""Canonical, finite JSON encoding at persistent identity boundaries."""

import hashlib
import json
from typing import Any

from batchledger.errors import ValidationError


def canonical_json(value: Any) -> str:
    """Encode without whitespace, non-finite numbers, or unordered object keys."""
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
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

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError) as exc:
        raise ValidationError(f"Invalid JSON: {exc}") from exc


def digest(value: Any) -> str:
    """Hash canonical UTF-8 JSON."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
