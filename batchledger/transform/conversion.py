"""Explicit scalar conversions without truncation or truthiness guessing."""

from datetime import date, datetime
import math
import re
from typing import Any

from batchledger.codec import parse_json
from batchledger.errors import ValidationError
from batchledger.transform.rows import json_value, read_field
from batchledger.transform.validation import choice, field, keys


TARGETS = {"integer", "number", "boolean", "string", "date", "datetime", "json"}
INTEGER = re.compile(r"[+-]?[0-9]+\Z")
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


def validate(operation: dict[str, Any]) -> None:
    """Validate a cast declaration independently of any records."""
    keys(
        operation,
        {"op", "field", "to"},
        {"target", "overwrite", "allow_null", "on_error"},
        "cast",
    )
    field(operation["field"])
    choice(operation["to"], TARGETS, "cast.to")
    if "target" in operation:
        field(operation["target"])
    for option in ("overwrite", "allow_null"):
        if option in operation and type(operation[option]) is not bool:
            raise ValidationError(f"cast.{option} must be boolean")
    choice(operation.get("on_error", "error"), {"error", "null"}, "cast.on_error")


def convert(value: Any, target: str) -> Any:
    """Convert only explicitly supported representations; null is handled by caller."""
    if target == "integer":
        if type(value) is int:
            return value
        if isinstance(value, str) and INTEGER.fullmatch(value):
            try:
                return int(value)
            except ValueError as exc:
                raise ValidationError("integer representation is too long") from exc
        raise ValidationError("integer requires an integer or decimal digit string")
    if target == "number":
        if type(value) in (int, float) or (
            isinstance(value, str) and NUMBER.fullmatch(value)
        ):
            try:
                converted = float(value)
            except (ValueError, OverflowError) as exc:
                raise ValidationError(
                    "number is outside the finite float range"
                ) from exc
            if math.isfinite(converted):
                return converted
        raise ValidationError("number requires a finite numeric representation")
    if target == "boolean":
        if type(value) is bool:
            return value
        if value == "true":
            return True
        if value == "false":
            return False
        raise ValidationError("boolean accepts only booleans or lowercase true/false")
    if target == "string":
        if type(value) is str:
            return value
        if type(value) is bool:
            return "true" if value else "false"
        if type(value) in (int, float):
            if type(value) is float and not math.isfinite(value):
                raise ValidationError("cannot stringify non-finite number")
            return str(value)
        raise ValidationError("string accepts only scalar string, boolean or number")
    if target == "date":
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            raise ValidationError("date requires YYYY-MM-DD")
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ValidationError("invalid calendar date") from exc
    if target == "datetime":
        if not isinstance(value, str) or "T" not in value:
            raise ValidationError("datetime requires ISO 8601 with T and timezone")
        try:
            converted_datetime = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError("invalid ISO datetime") from exc
        if converted_datetime.tzinfo is None or converted_datetime.utcoffset() is None:
            raise ValidationError("datetime must have an explicit timezone")
        return converted_datetime.isoformat()
    if target == "json":
        if not isinstance(value, str):
            raise ValidationError("json conversion requires a JSON string")
        parsed = parse_json(value)
        # The parsed value occupies a field one level below the record root.
        # Validate here so on_error:null applies to Unicode and nesting failures.
        json_value(parsed, depth=1)
        return parsed
    raise ValidationError(f"Unsupported conversion target: {target}")


def apply(record: dict[str, Any], operation: dict[str, Any]) -> dict[str, Any]:
    """Cast one field; failures become null only under an explicit policy."""
    source = operation["field"]
    target = operation.get("target", source)
    if target != source and target in record and not operation.get("overwrite", False):
        raise ValidationError(f"cast would overwrite field: {target}")
    value = read_field(record, source)
    try:
        if value is None:
            if not operation.get("allow_null", True):
                raise ValidationError("null is not allowed for this cast")
            converted = None
        else:
            converted = convert(value, operation["to"])
    except ValidationError:
        if operation.get("on_error", "error") != "null":
            raise
        converted = None
    return dict(record, **{target: converted})
