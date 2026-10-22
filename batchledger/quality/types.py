"""Immutable rule contracts and issue records."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Rule:
    """A validated quality rule; options are canonical JSON text."""

    id: str
    kind: str
    severity: str
    field: str | None
    options_json: str

    def options(self) -> dict[str, Any]:
        """Return an isolated options object, preventing caller mutation."""
        from batchledger.codec import parse_json

        return parse_json(self.options_json)


@dataclass(frozen=True)
class Issue:
    """An observation without raw values, using one-based source row numbers."""

    row: int | None
    rule_id: str
    code: str
    message: str
    severity: str = "error"
    field: str | None = None
    related_row: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Render the stable report representation."""
        return {
            "row": self.row,
            "rule_id": self.rule_id,
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "field": self.field,
            "related_row": self.related_row,
        }


@dataclass(frozen=True)
class RowDecision:
    """One isolated record and its complete row-level decision."""

    row_number: int
    record: dict[str, Any]
    accepted: bool
    issues: tuple[Issue, ...]


@dataclass
class QualityResult:
    """Materialized convenience result, bounded by QualitySpec.max_records."""

    accepted: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)
