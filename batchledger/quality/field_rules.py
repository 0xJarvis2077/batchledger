"""Compiled row-local checks, independent of persistence and reporting."""

from typing import Any

from batchledger.codec import canonical_json
from batchledger.quality.pattern import Pattern
from batchledger.quality.types import Issue, Rule
from batchledger.quality.values import matches_type


class FieldCheck:
    """Compile one scalar rule once and apply it to many records."""

    def __init__(self, rule: Rule):
        self.rule = rule
        self.options = rule.options()
        self.pattern = None
        self.choices: set[str] = set()
        if rule.kind == "regex":
            self.pattern = Pattern(
                self.options["pattern"], self.options.get("ignore_case", False)
            )
        elif rule.kind == "enum":
            self.choices = {canonical_json(item) for item in self.options["values"]}

    def check(self, record: dict[str, Any], row_number: int) -> Issue | None:
        """Return one issue, or None; missing optional fields are skipped."""
        rule = self.rule
        field = rule.field
        if rule.kind == "required":
            if field not in record:
                return self.issue(row_number, "required", "Required field is missing")
            value = record[field]
            if value is None and not self.options.get("allow_null", False):
                return self.issue(row_number, "required_null", "Required field is null")
            if (
                isinstance(value, str)
                and not value.strip()
                and not self.options.get("allow_blank", False)
            ):
                return self.issue(
                    row_number, "required_blank", "Required field is blank"
                )
            return None
        if field not in record:
            return None
        value = record[field]
        if rule.kind == "type":
            if value is None and self.options.get("nullable", False):
                return None
            expected = self.options["type"]
            if not matches_type(value, expected):
                return self.issue(row_number, "type", f"Expected JSON type {expected}")
        elif rule.kind == "range":
            if not matches_type(value, "number"):
                return self.issue(row_number, "range_type", "Range requires a number")
            for bound, exclusive, direction in (
                ("min", "min_exclusive", -1),
                ("max", "max_exclusive", 1),
            ):
                if bound not in self.options:
                    continue
                limit = self.options[bound]
                outside = value < limit if direction == -1 else value > limit
                if outside or (self.options.get(exclusive, False) and value == limit):
                    return self.issue(
                        row_number, "range", f"Value violates {bound} bound"
                    )
        elif rule.kind == "length":
            if not isinstance(value, (str, list, dict)):
                return self.issue(
                    row_number, "length_type", "Length requires string, array or object"
                )
            size = len(value)
            if "min" in self.options and size < self.options["min"]:
                return self.issue(row_number, "length", "Length is below minimum")
            if "max" in self.options and size > self.options["max"]:
                return self.issue(row_number, "length", "Length exceeds maximum")
        elif rule.kind == "enum":
            if canonical_json(value) not in self.choices:
                return self.issue(
                    row_number, "enum", "Value is outside the allowed set"
                )
        elif rule.kind == "regex":
            if not isinstance(value, str):
                return self.issue(row_number, "regex_type", "Pattern requires a string")
            if self.pattern is not None and not self.pattern.fullmatch(value):
                return self.issue(
                    row_number, "regex", "Value does not match the pattern"
                )
        return None

    def issue(self, row: int, code: str, message: str) -> Issue:
        return Issue(
            row, self.rule.id, code, message, self.rule.severity, self.rule.field
        )
