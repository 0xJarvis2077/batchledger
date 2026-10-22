"""Bounded field summaries that never retain input values."""

from collections import Counter
from typing import Any

from batchledger.quality.values import json_type


class FieldStatistics:
    """Track the first N encountered fields, with a visible truncation signal."""

    def __init__(self, maximum_fields: int):
        self.maximum_fields = maximum_fields
        self.total_rows = 0
        self.fields: dict[str, dict[str, Any]] = {}
        self.untracked_observations = 0

    def observe(self, record: dict[str, Any]) -> None:
        self.total_rows += 1
        for name in sorted(record):
            if name not in self.fields:
                if len(self.fields) >= self.maximum_fields:
                    self.untracked_observations += 1
                    continue
                self.fields[name] = {
                    "present": 0,
                    "null": 0,
                    "blank": 0,
                    "types": Counter(),
                    "min_length": None,
                    "max_length": None,
                }
            stats = self.fields[name]
            value = record[name]
            stats["present"] += 1
            stats["types"][json_type(value)] += 1
            if value is None:
                stats["null"] += 1
            if isinstance(value, str) and not value.strip():
                stats["blank"] += 1
            if isinstance(value, (str, list, dict)):
                size = len(value)
                current_min = stats["min_length"]
                current_max = stats["max_length"]
                stats["min_length"] = (
                    size if current_min is None else min(size, current_min)
                )
                stats["max_length"] = (
                    size if current_max is None else max(size, current_max)
                )

    def to_dict(self) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        for name, stats in sorted(self.fields.items()):
            fields[name] = {
                **stats,
                "types": dict(sorted(stats["types"].items())),
                "missing": self.total_rows - stats["present"],
            }
        return {
            "fields": fields,
            "tracked_fields": len(fields),
            "untracked_field_observations": self.untracked_observations,
            "truncated": self.untracked_observations > 0,
        }
