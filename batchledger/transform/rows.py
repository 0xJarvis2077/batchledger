"""Immutable provenance envelopes around independently owned JSON records."""

from dataclasses import dataclass
from typing import Any

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import ValidationError


def json_value(value: Any, depth: int = 0) -> None:
    """Reject Python-only types before serialization can silently coerce them."""
    if depth > 64:
        raise ValidationError("JSON nesting exceeds 64 levels")
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeError as exc:
            raise ValidationError("JSON strings must be valid UTF-8") from exc
        return
    if value is None or type(value) in (bool, int, float):
        return
    if isinstance(value, dict):
        for name, child in value.items():
            if not isinstance(name, str):
                raise ValidationError("Record object keys must be strings")
            json_value(name, depth + 1)
            json_value(child, depth + 1)
        return
    if isinstance(value, list):
        for child in value:
            json_value(child, depth + 1)
        return
    raise ValidationError(f"Unsupported JSON type: {type(value).__name__}")


def copy_record(record: Any) -> dict[str, Any]:
    """Validate and deep-copy one record so outputs never alias inputs."""
    if not isinstance(record, dict):
        raise ValidationError("Every input row must be a JSON object")
    json_value(record)
    return parse_json(canonical_json(record))


@dataclass(frozen=True)
class Row:
    """A record and its one-based source row identities."""

    data: dict[str, Any]
    sources: tuple[int, ...]

    def with_data(self, data: dict[str, Any]) -> "Row":
        """Preserve provenance through a one-to-one transformation."""
        return Row(data, self.sources)


def read_field(record: dict[str, Any], name: str) -> Any:
    """Missing and explicit null have different semantics."""
    if name not in record:
        raise ValidationError(f"Missing field: {name}")
    return record[name]
