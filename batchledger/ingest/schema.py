"""Conservative type evidence: schema inference never coerces source values."""

from collections.abc import Iterable
from dataclasses import dataclass

from batchledger.ingest.profile import DatasetProfile, ProfileOptions, profile_records


@dataclass(frozen=True)
class FieldSchema:
    """Observed field shape; required and nullable are independent facts."""

    name: str
    types: tuple[str, ...]
    required: bool
    nullable: bool

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "types": list(self.types),
            "required": self.required,
            "nullable": self.nullable,
        }


@dataclass(frozen=True)
class InferredSchema:
    """Suggestions from the consumed records, not guarantees about future rows."""

    rows_observed: int
    fields: tuple[FieldSchema, ...]

    def to_dict(self) -> dict:
        return {
            "rows_observed": self.rows_observed,
            "fields": [item.to_dict() for item in self.fields],
        }


def schema_from_profile(profile: DatasetProfile) -> InferredSchema:
    """Derive evidence without rereading input or persisting private example values."""
    fields = []
    for column in profile.columns:
        types = {name for name, _ in column.types if name != "null"}
        if "integer" in types and "number" in types:
            types.remove("integer")
        fields.append(
            FieldSchema(
                column.name, tuple(sorted(types)), column.missing == 0, column.nulls > 0
            )
        )
    return InferredSchema(profile.rows, tuple(fields))


def infer_schema(
    records: Iterable[dict], options: ProfileOptions | None = None
) -> InferredSchema:
    """Inspect every supplied row under explicit profile budgets.

    CSV numeric-looking strings remain strings. Callers needing a sample may
    explicitly supply itertools.islice; rows_observed discloses the evidence size.
    """
    return schema_from_profile(profile_records(records, options))
