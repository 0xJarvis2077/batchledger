"""Non-mutating field selection, removal, simultaneous rename and defaults."""

from typing import Any

from batchledger.errors import ValidationError
from batchledger.transform.rows import copy_record, read_field
from batchledger.transform.validation import (
    choice,
    field,
    field_list,
    keys,
    object_value,
)


NAMES = {"select", "drop", "rename", "defaults"}


def validate(operation: dict[str, Any]) -> None:
    """Validate projection options before consuming any input rows."""
    name = operation["op"]
    if name in {"select", "drop"}:
        keys(operation, {"op", "fields"}, {"missing"}, name)
        field_list(operation["fields"], allow_empty=name == "select")
        choice(operation.get("missing", "error"), {"error", "ignore"}, "missing")
    elif name == "rename":
        keys(operation, {"op", "mapping"}, {"missing"}, name)
        mapping = object_value(operation["mapping"], "rename.mapping")
        if not mapping:
            raise ValidationError("rename.mapping must not be empty")
        for source, destination in mapping.items():
            field(source)
            field(destination)
        if len(set(mapping.values())) != len(mapping):
            raise ValidationError("rename destinations must be unique")
        choice(operation.get("missing", "error"), {"error", "ignore"}, "missing")
    elif name == "defaults":
        keys(operation, {"op", "values"}, {"on_null"}, name)
        values = object_value(operation["values"], "defaults.values")
        for name in values:
            field(name)
        copy_record(values)
        if type(operation.get("on_null", False)) is not bool:
            raise ValidationError("defaults.on_null must be boolean")


def apply(record: dict[str, Any], operation: dict[str, Any]) -> dict[str, Any]:
    """Apply a validated projection; rename collisions are always errors."""
    name = operation["op"]
    ignore_missing = operation.get("missing", "error") == "ignore"
    if name == "select":
        result = {}
        for key in operation["fields"]:
            if key not in record and ignore_missing:
                continue
            result[key] = read_field(record, key)
        return result
    if name == "drop":
        if not ignore_missing:
            for key in operation["fields"]:
                read_field(record, key)
        return {
            key: value
            for key, value in record.items()
            if key not in operation["fields"]
        }
    if name == "rename":
        mapping = operation["mapping"]
        if not ignore_missing:
            for source in mapping:
                read_field(record, source)
        result = {}
        for key, value in record.items():
            destination = mapping.get(key, key)
            if destination in result:
                raise ValidationError(f"rename would overwrite field: {destination}")
            result[destination] = value
        return result
    result = dict(record)
    for key, value in copy_record(operation["values"]).items():
        if key not in result or (
            operation.get("on_null", False) and result[key] is None
        ):
            result[key] = value
    return result
