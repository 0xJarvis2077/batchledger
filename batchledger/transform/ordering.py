"""Stable sorting and duplicate reconciliation over bounded record batches."""

from functools import cmp_to_key
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.transform.rows import Row, read_field
from batchledger.transform.validation import (
    choice,
    field,
    field_list,
    keys,
    object_value,
)


def record_key(record: dict, fields: list[str]) -> str:
    """Composite keys retain JSON type distinctions and null explicitly."""
    return canonical_json([read_field(record, name) for name in fields])


def validate(operation: dict[str, Any]) -> None:
    """Validate sorting fields or duplicate selection policy."""
    if operation["op"] == "dedupe":
        keys(operation, {"op", "keys"}, {"keep"}, "dedupe")
        field_list(operation["keys"], "dedupe.keys")
        choice(
            operation.get("keep", "first"), {"first", "last", "error"}, "dedupe.keep"
        )
        return
    keys(operation, {"op", "by"}, set(), "sort")
    if not isinstance(operation["by"], list) or not operation["by"]:
        raise ValidationError("sort.by must be a nonempty list")
    names = []
    for raw in operation["by"]:
        spec = object_value(raw, "sort key")
        keys(spec, {"field"}, {"descending", "nulls"}, "sort key")
        names.append(field(spec["field"]))
        if type(spec.get("descending", False)) is not bool:
            raise ValidationError("sort.descending must be boolean")
        choice(spec.get("nulls", "last"), {"first", "last"}, "sort.nulls")
    if len(names) != len(set(names)):
        raise ValidationError("sort fields must be unique")


def deduplicate(rows: list[Row], operation: dict[str, Any]) -> list[Row]:
    """Keep first-key order and merge provenance, even when retaining last values."""
    seen: dict[str, Row] = {}
    keep = operation.get("keep", "first")
    for row in rows:
        key = record_key(row.data, operation["keys"])
        if key not in seen:
            seen[key] = row
            continue
        if keep == "error":
            raise ValidationError(f"Duplicate key at source row {row.sources[0]}")
        previous = seen[key]
        retained = row.data if keep == "last" else previous.data
        sources = tuple(sorted(set(previous.sources + row.sources)))
        seen[key] = Row(retained, sources)
    return list(seen.values())


def sortable(value: Any) -> tuple[int, Any]:
    """Total ordering for scalar JSON: booleans, numbers, then strings."""
    if type(value) is bool:
        return (0, value)
    if type(value) in (int, float):
        return (1, value)
    if isinstance(value, str):
        return (2, value)
    raise ValidationError("sort values must be scalar JSON or null")


def sort_rows(rows: list[Row], operation: dict[str, Any]) -> list[Row]:
    """Apply stable multi-key sorting with null placement independent of direction."""
    specifications = operation["by"]
    for row in rows:
        for spec in specifications:
            value = read_field(row.data, spec["field"])
            if value is not None:
                sortable(value)

    def compare(left: Row, right: Row) -> int:
        for spec in specifications:
            a, b = left.data[spec["field"]], right.data[spec["field"]]
            if a is None or b is None:
                if a is b:
                    continue
                null_first = spec.get("nulls", "last") == "first"
                return -1 if (a is None) == null_first else 1
            a_key, b_key = sortable(a), sortable(b)
            result = (a_key > b_key) - (a_key < b_key)
            if result:
                return -result if spec.get("descending", False) else result
        return 0

    return sorted(rows, key=cmp_to_key(compare))
