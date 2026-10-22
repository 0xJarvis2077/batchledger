"""Versioned and immutable transformation plans."""

from dataclasses import dataclass
from typing import Any

from batchledger.codec import canonical_json, digest, parse_json
from batchledger.errors import ValidationError
from batchledger.transform.operations import validate
from batchledger.transform.rows import json_value
from batchledger.transform.validation import keys, object_value, positive_int


@dataclass(frozen=True)
class TransformPlan:
    """Canonical configuration insulated from caller mutation."""

    _json: str

    @classmethod
    def from_dict(cls, mapping: dict[str, Any]) -> "TransformPlan":
        """Validate all configuration before records are consumed."""
        value = object_value(mapping, "plan")
        json_value(value)
        keys(value, {"operations"}, {"version", "max_rows", "max_bytes"}, "plan")
        if type(value.get("version", 1)) is not int or value.get("version", 1) != 1:
            raise ValidationError("Only transform plan version 1 is supported")
        operations = value["operations"]
        if not isinstance(operations, list) or len(operations) > 100:
            raise ValidationError("operations must be a list with at most 100 entries")
        for index, raw in enumerate(operations):
            operation = object_value(raw, f"operation {index + 1}")
            validate(operation)
        normalized = {
            "version": 1,
            "operations": operations,
            "max_rows": positive_int(
                value.get("max_rows", 100_000), "max_rows", 10_000_000
            ),
            "max_bytes": positive_int(
                value.get("max_bytes", 64 * 1024 * 1024), "max_bytes", 2**40
            ),
        }
        encoded = canonical_json(normalized)
        if len(encoded.encode("utf-8")) > 8 * 1024 * 1024:
            raise ValidationError("Plan exceeds 8 MiB configuration limit")
        return cls(encoded)

    def to_dict(self) -> dict[str, Any]:
        """Return a mutable copy for serialization or editing."""
        return parse_json(self._json)

    @property
    def fingerprint(self) -> str:
        """Content identity includes explicit resource bounds."""
        return digest(self.to_dict())

    @property
    def operations(self) -> list[dict[str, Any]]:
        return self.to_dict()["operations"]

    @property
    def max_rows(self) -> int:
        return self.to_dict()["max_rows"]

    @property
    def max_bytes(self) -> int:
        return self.to_dict()["max_bytes"]
