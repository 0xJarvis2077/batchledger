"""Streaming, bounded statistical summaries that do not retain example records."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from batchledger.codec import digest
from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.json_reader import validate_record
from batchledger.ingest.options import ReadOptions


def value_type(value: Any) -> str:
    """Name a finite JSON value without conflating booleans and integers."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


@dataclass(frozen=True)
class ProfileOptions:
    """Bound all accumulated state independently from input file limits."""

    max_rows: int = 1_000_000
    max_columns: int = 1_000
    max_distinct_per_column: int = 1_000

    def __post_init__(self) -> None:
        for name in ("max_rows", "max_columns", "max_distinct_per_column"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise IntakeError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class ColumnProfile:
    """Exact aggregate values except distinct count once its memory cap is reached."""

    name: str
    present: int
    missing: int
    nulls: int
    types: tuple[tuple[str, int], ...]
    distinct_count: int | None
    distinct_lower_bound: int
    minimum: int | float | None
    maximum: int | float | None
    min_length: int | None
    max_length: int | None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "present": self.present,
            "missing": self.missing,
            "nulls": self.nulls,
            "types": dict(self.types),
            "distinct_count": self.distinct_count,
            "distinct_lower_bound": self.distinct_lower_bound,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "min_length": self.min_length,
            "max_length": self.max_length,
        }


@dataclass(frozen=True)
class DatasetProfile:
    """A stable summary of every consumed record; fields are sorted by name."""

    rows: int
    columns: tuple[ColumnProfile, ...]

    def to_dict(self) -> dict:
        return {
            "rows": self.rows,
            "columns": [column.to_dict() for column in self.columns],
        }


@dataclass
class _ColumnAccumulator:
    present: int = 0
    nulls: int = 0
    types: dict[str, int] = field(default_factory=dict)
    identities: set[str] = field(default_factory=set)
    distinct_overflow: bool = False
    minimum: int | float | None = None
    maximum: int | float | None = None
    min_length: int | None = None
    max_length: int | None = None

    def add(self, value: Any, distinct_budget: int) -> None:
        self.present += 1
        kind = value_type(value)
        self.types[kind] = self.types.get(kind, 0) + 1
        if value is None:
            self.nulls += 1
        if not self.distinct_overflow:
            identity = digest(value)
            if identity not in self.identities:
                if len(self.identities) >= distinct_budget:
                    self.distinct_overflow = True
                else:
                    self.identities.add(identity)
        if kind in ("integer", "number"):
            self.minimum = value if self.minimum is None else min(self.minimum, value)
            self.maximum = value if self.maximum is None else max(self.maximum, value)
        if kind == "string":
            length = len(value)
            self.min_length = (
                length if self.min_length is None else min(self.min_length, length)
            )
            self.max_length = (
                length if self.max_length is None else max(self.max_length, length)
            )

    def finish(self, name: str, rows: int) -> ColumnProfile:
        lower_bound = len(self.identities) + int(self.distinct_overflow)
        return ColumnProfile(
            name=name,
            present=self.present,
            missing=rows - self.present,
            nulls=self.nulls,
            types=tuple(sorted(self.types.items())),
            distinct_count=None if self.distinct_overflow else len(self.identities),
            distinct_lower_bound=lower_bound,
            minimum=self.minimum,
            maximum=self.maximum,
            min_length=self.min_length,
            max_length=self.max_length,
        )


def profile_records(
    records: Iterable[dict], options: ProfileOptions | None = None
) -> DatasetProfile:
    """Consume records once with O(columns * distinct_budget) retained identities.

    Distinct counts identify canonical JSON values, so 1, 1.0, and True have
    separate identities. They are not SQL-style coercive uniqueness decisions.
    Invalid values fail even if a previous distinct counter has saturated.
    """
    options = options or ProfileOptions()
    validation = ReadOptions(max_columns=options.max_columns)
    columns: dict[str, _ColumnAccumulator] = {}
    count = 0
    for count, record in enumerate(records, start=1):
        if count > options.max_rows:
            raise IntakeLimitError("profile exceeds row limit", line=count)
        validate_record(record, validation, "profile", count)
        for name, value in record.items():
            if name not in columns:
                if len(columns) >= options.max_columns:
                    raise IntakeLimitError(
                        "profile exceeds total column limit", line=count
                    )
                columns[name] = _ColumnAccumulator()
            columns[name].add(value, options.max_distinct_per_column)
    return DatasetProfile(
        count, tuple(columns[name].finish(name, count) for name in sorted(columns))
    )
