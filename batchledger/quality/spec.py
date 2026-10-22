"""Versioned configuration for reproducible quality decisions."""

from dataclasses import dataclass
from typing import Any

from batchledger.codec import canonical_json, digest, parse_json
from batchledger.errors import ValidationError
from batchledger.quality.config import check_keys, integer, names, object_value
from batchledger.quality.rule_spec import parse_rule
from batchledger.quality.types import Rule


@dataclass(frozen=True)
class QualitySpec:
    """Validated rules and hard limits; construct through from_dict."""

    rules: tuple[Rule, ...]
    allowed_fields: tuple[str, ...] | None = None
    min_rows: int = 0
    max_rows: int | None = None
    max_errors: int | None = None
    max_records: int = 100_000
    max_issues: int = 1_000
    max_record_bytes: int = 1_048_576
    max_unique_values: int = 100_000
    max_field_stats: int = 256

    @classmethod
    def from_dict(cls, value: Any) -> "QualitySpec":
        """Reject unknown syntax and invalid limits before consuming records."""
        data = object_value(value, "quality spec")
        canonical_json(data)
        allowed = {
            "version",
            "rules",
            "allowed_fields",
            "min_rows",
            "max_rows",
            "max_errors",
            "max_records",
            "max_issues",
            "max_record_bytes",
            "max_unique_values",
            "max_field_stats",
        }
        check_keys(data, allowed, "quality spec")
        if type(data.get("version", 1)) is not int or data.get("version", 1) != 1:
            raise ValidationError("Only quality specification version 1 is supported")
        raw_rules = data.get("rules", [])
        if not isinstance(raw_rules, list) or len(raw_rules) > 1000:
            raise ValidationError("rules must be an array with at most 1000 entries")
        rules = tuple(parse_rule(rule, i) for i, rule in enumerate(raw_rules))
        if len({rule.id for rule in rules}) != len(rules):
            raise ValidationError("Rule ids must be unique")
        if any(rule.id.startswith("$") for rule in rules):
            raise ValidationError("Rule ids starting with $ are reserved")
        fields = None
        if "allowed_fields" in data:
            fields = names(data["allowed_fields"], "allowed_fields", allow_empty=True)
        limits: dict[str, Any] = {}
        for name, minimum in (
            ("min_rows", 0),
            ("max_records", 1),
            ("max_issues", 0),
            ("max_record_bytes", 1),
            ("max_unique_values", 1),
            ("max_field_stats", 0),
        ):
            if name in data:
                limits[name] = integer(data[name], name, minimum=minimum)
        for name in ("max_rows", "max_errors"):
            if name in data:
                limits[name] = None if data[name] is None else integer(data[name], name)
        spec = cls(rules=rules, allowed_fields=fields, **limits)
        if spec.max_rows is not None and spec.min_rows > spec.max_rows:
            raise ValidationError("min_rows cannot exceed max_rows")
        if spec.min_rows > spec.max_records:
            raise ValidationError("min_rows cannot exceed the max_records hard limit")
        return spec

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical explicit-default configuration."""
        rules: list[dict[str, Any]] = []
        for rule in self.rules:
            item = {
                "id": rule.id,
                "kind": rule.kind,
                "severity": rule.severity,
                **parse_json(rule.options_json),
            }
            if rule.field is not None:
                item["field"] = rule.field
            rules.append(item)
        result: dict[str, Any] = {
            "version": 1,
            "rules": rules,
            "min_rows": self.min_rows,
            "max_rows": self.max_rows,
            "max_errors": self.max_errors,
            "max_records": self.max_records,
            "max_issues": self.max_issues,
            "max_record_bytes": self.max_record_bytes,
            "max_unique_values": self.max_unique_values,
            "max_field_stats": self.max_field_stats,
        }
        if self.allowed_fields is not None:
            result["allowed_fields"] = list(self.allowed_fields)
        return result

    @property
    def fingerprint(self) -> str:
        """Stable configuration identity, including default resource limits."""
        return digest(self.to_dict())
