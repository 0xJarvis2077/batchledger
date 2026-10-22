"""Cross-field comparisons with explicit missing and type semantics."""

from typing import Any

from batchledger.quality.types import Issue, Rule
from batchledger.quality.values import equal_values, matches_type


class CompareCheck:
    """Evaluate one relation between literal top-level fields."""

    def __init__(self, rule: Rule):
        self.rule = rule
        self.options = rule.options()

    def check(self, record: dict[str, Any], row: int) -> Issue | None:
        left_name = self.rule.field
        right_name = self.options["other"]
        if left_name not in record or right_name not in record:
            if self.options.get("ignore_null", True):
                return None
            return self.issue(row, "compare_missing", "Comparison field is missing")
        left, right = record[left_name], record[right_name]
        if (left is None or right is None) and self.options.get("ignore_null", True):
            return None
        operator = self.options["operator"]
        if operator == "eq":
            result = equal_values(left, right)
        elif operator == "ne":
            result = not equal_values(left, right)
        else:
            numeric = matches_type(left, "number") and matches_type(right, "number")
            strings = isinstance(left, str) and isinstance(right, str)
            if not numeric and not strings:
                return self.issue(
                    row, "compare_type", "Ordering needs two numbers or two strings"
                )
            if operator == "lt":
                result = left < right
            elif operator == "le":
                result = left <= right
            elif operator == "gt":
                result = left > right
            else:
                result = left >= right
        if result:
            return None
        return self.issue(row, "compare", f"Fields violate {operator} comparison")

    def issue(self, row: int, code: str, message: str) -> Issue:
        return Issue(
            row, self.rule.id, code, message, self.rule.severity, self.rule.field
        )
