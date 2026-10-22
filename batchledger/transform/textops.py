"""Unicode text normalization with literal replacement, never regex execution."""

from typing import Any

from batchledger.errors import ValidationError
from batchledger.transform.rows import read_field
from batchledger.transform.text_budget import available_value_bytes, replace_bounded
from batchledger.transform.validation import choice, field, keys


MODES = {"strip", "lower", "upper", "casefold", "replace"}


def validate(operation: dict[str, Any]) -> None:
    """Each text mode accepts only its meaningful options."""
    mode = choice(operation.get("mode"), MODES, "text.mode")
    required = {"op", "field", "mode"}
    optional = {"target", "overwrite", "allow_null"}
    if mode == "strip":
        optional.add("chars")
    elif mode == "replace":
        required.update({"old", "new"})
        optional.add("count")
    keys(operation, required, optional, "text")
    field(operation["field"])
    if "target" in operation:
        field(operation["target"])
    for option in ("overwrite", "allow_null"):
        if option in operation and type(operation[option]) is not bool:
            raise ValidationError(f"text.{option} must be boolean")
    if "chars" in operation and (
        not isinstance(operation["chars"], str) or not operation["chars"]
    ):
        raise ValidationError("strip.chars must be a nonempty string")
    if mode == "replace":
        if not isinstance(operation["old"], str) or not operation["old"]:
            raise ValidationError("replace.old must be a nonempty string")
        if not isinstance(operation["new"], str):
            raise ValidationError("replace.new must be a string")
        count = operation.get("count", -1)
        if type(count) is not int or count < -1:
            raise ValidationError("replace.count must be -1 or a nonnegative integer")


def apply(
    record: dict[str, Any], operation: dict[str, Any], max_bytes: int | None = None
) -> dict[str, Any]:
    """Transform a string or preserve an explicitly allowed null."""
    source = operation["field"]
    target = operation.get("target", source)
    if target != source and target in record and not operation.get("overwrite", False):
        raise ValidationError(f"text would overwrite field: {target}")
    value = read_field(record, source)
    if value is None and operation.get("allow_null", True):
        return dict(record, **{target: None})
    if not isinstance(value, str):
        raise ValidationError("text operation requires a string")
    mode = operation["mode"]
    if mode == "strip":
        result = value.strip(operation.get("chars"))
    elif mode == "lower":
        result = value.lower()
    elif mode == "upper":
        result = value.upper()
    elif mode == "casefold":
        result = value.casefold()
    else:
        available = (
            None
            if max_bytes is None
            else available_value_bytes(record, target, max_bytes)
        )
        result = replace_bounded(
            value,
            operation["old"],
            operation["new"],
            operation.get("count", -1),
            available,
        )
    return dict(record, **{target: result})
