"""Typed immutable catalog views; rows remain independent JSON objects."""

from dataclasses import asdict, dataclass
from typing import Any

from batchledger.codec import parse_json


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
        values["metadata"] = parse_json(values["metadata"])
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
