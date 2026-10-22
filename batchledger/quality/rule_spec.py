"""Parsing of the closed quality-rule language."""

import re
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.quality.config import (
    boolean, check_keys, integer, names, number, object_value, text,
)
from batchledger.quality.types import Rule

RULE_OPTIONS = {
    "required": {"allow_null", "allow_blank"},
    "type": {"type", "nullable"},
    "range": {"min", "max", "min_exclusive", "max_exclusive"},
    "length": {"min", "max"},
    "enum": {"values"},
    "regex": {"pattern", "ignore_case"},
    "unique": {"fields", "ignore_null"},
    "compare": {"other", "operator", "ignore_null"},
}
JSON_TYPES = {"string", "integer", "number", "boolean", "array", "object", "null"}


def parse_rule(value: Any, index: int) -> Rule:
    """Parse one rule and validate all options before data processing begins."""
    data = object_value(value, f"rules[{index}]")
    rule_id = text(data.get("id"), f"rules[{index}].id")
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in RULE_OPTIONS:
        raise ValidationError(f"{rule_id}: unsupported rule kind")
    allowed = {"id", "kind", "field", "severity"} | RULE_OPTIONS[kind]
    check_keys(data, allowed, rule_id)
    severity = data.get("severity", "error")
    if severity not in ("error", "warning"):
        raise ValidationError(f"{rule_id}: severity must be error or warning")
    field = None if kind == "unique" else text(data.get("field"), f"{rule_id}.field")
    if kind == "unique" and "field" in data:
        raise ValidationError(f"{rule_id}: unique uses fields, not field")
    options = {key: data[key] for key in RULE_OPTIONS[kind] if key in data}
    validate_options(kind, options, rule_id)
    return Rule(rule_id, kind, severity, field, canonical_json(options))


def validate_options(kind: str, opts: dict[str, Any], label: str) -> None:
    """Validate syntax and incompatible bounds for each supported rule kind."""
    if kind == "required":
        for option in ("allow_null", "allow_blank"):
            if option in opts:
                boolean(opts[option], f"{label}.{option}")
    elif kind == "type":
        if not isinstance(opts.get("type"), str) or opts["type"] not in JSON_TYPES:
            raise ValidationError(f"{label}: type must be one of {sorted(JSON_TYPES)}")
        if "nullable" in opts:
            boolean(opts["nullable"], f"{label}.nullable")
    elif kind in ("range", "length"):
        if "min" not in opts and "max" not in opts:
            raise ValidationError(f"{label}: at least one bound is required")
        for bound in ("min", "max"):
            if bound in opts:
                if kind == "length":
                    integer(opts[bound], f"{label}.{bound}")
                else:
                    number(opts[bound], f"{label}.{bound}")
        if "min" in opts and "max" in opts and opts["min"] > opts["max"]:
            raise ValidationError(f"{label}: min exceeds max")
        for flag in ("min_exclusive", "max_exclusive"):
            if flag in opts:
                boolean(opts[flag], f"{label}.{flag}")
                if flag[:3] not in opts:
                    raise ValidationError(f"{label}: {flag} requires its bound")
    elif kind == "enum":
        values = opts.get("values")
        if not isinstance(values, list) or not values or len(values) > 1000:
            raise ValidationError(f"{label}: values must contain 1..1000 JSON values")
        encoded = [canonical_json(value) for value in values]
        if len(encoded) != len(set(encoded)):
            raise ValidationError(f"{label}: duplicate enum values")
    elif kind == "regex":
        pattern = text(opts.get("pattern"), f"{label}.pattern", maximum=256)
        if "ignore_case" in opts:
            boolean(opts["ignore_case"], f"{label}.ignore_case")
        # Keep the public syntax to linear-shaped patterns. Complex backtracking
        # constructs are rejected before invoking the standard-library engine.
        if "(?" in pattern or re.search(r"\\[1-9]", pattern):
            raise ValidationError(f"{label}: lookaround, groups and backrefs are disabled")
        if "(" in pattern or ")" in pattern or "|" in pattern:
            raise ValidationError(f"{label}: grouping and alternation are disabled")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValidationError(f"{label}: invalid regular expression: {exc}") from exc
    elif kind == "unique":
        names(opts.get("fields"), f"{label}.fields")
        if "ignore_null" in opts:
            boolean(opts["ignore_null"], f"{label}.ignore_null")
    elif kind == "compare":
        text(opts.get("other"), f"{label}.other")
        if opts.get("operator") not in ("eq", "ne", "lt", "le", "gt", "ge"):
            raise ValidationError(f"{label}: invalid comparison operator")
        if "ignore_null" in opts:
            boolean(opts["ignore_null"], f"{label}.ignore_null")
