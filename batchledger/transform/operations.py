"""Registry and dispatch for row-local transformation operations."""

from collections.abc import Iterable
from typing import Any

from batchledger.errors import ValidationError
from batchledger.transform import (
    conversion,
    expressions,
    grouping,
    lookup,
    ordering,
    projection,
    textops,
)
from batchledger.transform.validation import field, keys
from batchledger.transform.rows import Row


GLOBAL_NAMES = {"sort", "dedupe", "group", "lookup"}


def validate(operation: dict[str, Any]) -> None:
    """Validate one operation and its full option surface."""
    name = operation.get("op")
    if not isinstance(name, str):
        raise ValidationError("Operation requires a string op name")
    if name in projection.NAMES:
        projection.validate(operation)
    elif name == "cast":
        conversion.validate(operation)
    elif name == "text":
        textops.validate(operation)
    elif name == "derive":
        keys(operation, {"op", "field", "expression"}, {"overwrite"}, name)
        field(operation["field"])
        if type(operation.get("overwrite", False)) is not bool:
            raise ValidationError("derive.overwrite must be boolean")
        expressions.validate(operation["expression"])
    elif name == "filter":
        keys(operation, {"op", "where"}, set(), name)
        expressions.validate(operation["where"])
    elif name in {"sort", "dedupe"}:
        ordering.validate(operation)
    elif name == "group":
        grouping.validate(operation)
    elif name == "lookup":
        lookup.validate(operation)
    else:
        raise ValidationError(f"Unknown operation: {name}")


def apply(
    record: dict[str, Any], operation: dict[str, Any], max_bytes: int | None = None
) -> dict[str, Any] | None:
    """Return transformed record or None when a filter discards it."""
    name = operation["op"]
    if name in projection.NAMES:
        return projection.apply(record, operation)
    if name == "cast":
        return conversion.apply(record, operation)
    if name == "text":
        return textops.apply(record, operation, max_bytes)
    if name == "filter":
        return (
            record
            if expressions.boolean(
                expressions.evaluate(operation["where"], record, max_bytes)
            )
            else None
        )
    if name == "derive":
        target = operation["field"]
        if target in record and not operation.get("overwrite", False):
            raise ValidationError(f"derive would overwrite field: {target}")
        value = expressions.evaluate(operation["expression"], record, max_bytes)
        return dict(record, **{target: value})
    raise ValidationError(f"Unknown operation: {name}")


def apply_batch(rows: list[Row], operation: dict[str, Any]) -> Iterable[Row]:
    """Dispatch global operations while retaining provenance envelopes."""
    name = operation["op"]
    if name == "sort":
        return ordering.sort_rows(rows, operation)
    if name == "dedupe":
        return ordering.deduplicate(rows, operation)
    if name == "group":
        return grouping.group_rows(rows, operation)
    if name == "lookup":
        return lookup.lookup_rows(rows, operation)
    raise ValidationError(f"Not a batch operation: {name}")
