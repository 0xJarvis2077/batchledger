"""Bounded many-to-one lookup joins against explicit inline reference records."""

from collections.abc import Iterator
from typing import Any

from batchledger.errors import ValidationError
from batchledger.transform.ordering import record_key
from batchledger.transform.rows import Row, copy_record, read_field
from batchledger.transform.validation import (
    choice,
    field,
    field_list,
    keys,
    object_value,
)


def validate(operation: dict[str, Any]) -> None:
    """No implicit file loading, duplicate lookup keys, or destination collisions."""
    keys(
        operation,
        {"op", "left_keys", "right_keys", "records", "select"},
        {"mode", "overwrite"},
        "lookup",
    )
    left = field_list(operation["left_keys"], "lookup.left_keys")
    right = field_list(operation["right_keys"], "lookup.right_keys")
    if len(left) != len(right):
        raise ValidationError("lookup key lists must have equal length")
    choice(operation.get("mode", "left"), {"left", "inner"}, "lookup.mode")
    if type(operation.get("overwrite", False)) is not bool:
        raise ValidationError("lookup.overwrite must be boolean")
    selection = object_value(operation["select"], "lookup.select")
    if not selection:
        raise ValidationError("lookup.select must not be empty")
    for source, target in selection.items():
        field(source)
        field(target)
    if len(set(selection.values())) != len(selection):
        raise ValidationError("lookup destination names must be unique")
    records = operation["records"]
    if not isinstance(records, list) or len(records) > 10_000:
        raise ValidationError("lookup.records must contain at most 10000 records")
    seen = set()
    for raw in records:
        record = copy_record(raw)
        key = record_key(record, right)
        if key in seen:
            raise ValidationError("lookup reference keys must be unique")
        seen.add(key)
        for name in selection:
            read_field(record, name)


def lookup_rows(rows: list[Row], operation: dict[str, Any]) -> Iterator[Row]:
    """Enrich or discard rows without multiplying the input cardinality."""
    references = {
        record_key(row, operation["right_keys"]): row for row in operation["records"]
    }
    for row in rows:
        reference = references.get(record_key(row.data, operation["left_keys"]))
        if reference is None and operation.get("mode", "left") == "inner":
            continue
        data = dict(row.data)
        for source, target in operation["select"].items():
            if target in data and not operation.get("overwrite", False):
                raise ValidationError(f"lookup would overwrite field: {target}")
            data[target] = reference[source] if reference is not None else None
        yield row.with_data(copy_record(data))
