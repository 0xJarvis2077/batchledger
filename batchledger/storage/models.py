"""Typed immutable catalog views; rows remain independent JSON objects."""

from dataclasses import asdict, dataclass
from typing import Any

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import IntegrityError, ValidationError


def stored_object(payload: str, label: str) -> dict[str, Any]:
    """Treat malformed persisted JSON as damaged evidence, not caller input."""
    if not isinstance(payload, str):
        raise IntegrityError(f"stored {label} must be JSON text")
    try:
        value = parse_json(payload)
        if not isinstance(value, dict):
            raise IntegrityError(f"stored {label} must be a JSON object")
        canonical_json(value)
    except ValidationError as exc:
        raise IntegrityError(f"stored {label} is not valid finite JSON") from exc
    return value


@dataclass(frozen=True)
class Dataset:
    id: str
    name: str
    created_at: str
    row_count: int
    content_hash: str
    metadata: dict[str, Any]
    parent_id: str | None

    @classmethod
    def from_row(cls, row: Any) -> "Dataset":
        values = dict(row)
        values["metadata"] = stored_object(values["metadata"], "dataset metadata")
        return cls(**values)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Alias:
    name: str
    dataset_id: str
    revision: int
    updated_at: str

    def to_dict(self) -> dict:
        return asdict(self)
