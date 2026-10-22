"""Bounded issue samples and exact aggregate counts for quality runs."""

from collections import Counter
from typing import Any

from batchledger.codec import parse_json, canonical_json
from batchledger.errors import ValidationError
from batchledger.quality.gates import dataset_issues
from batchledger.quality.spec import QualitySpec
from batchledger.quality.types import Issue, RowDecision


class ReportBuilder:
    """Count every observation while retaining only a configured issue sample."""

    def __init__(self, spec: QualitySpec):
        self.spec = spec
        self.rows = 0
        self.accepted = 0
        self.rejected = 0
        self.row_errors = 0
        self.warnings = 0
        self.issue_count = 0
        self.samples: list[dict[str, Any]] = []
        self.rule_counts: Counter[str] = Counter()
        self.code_counts: Counter[str] = Counter()
        self._report: dict[str, Any] | None = None

    def _issue(self, issue: Issue) -> None:
        self.issue_count += 1
        self.rule_counts[issue.rule_id] += 1
        self.code_counts[issue.code] += 1
        if len(self.samples) < self.spec.max_issues:
            self.samples.append(issue.to_dict())

    def observe(self, decision: RowDecision) -> None:
        """Record one decision exactly once in source order."""
        if self._report is not None:
            raise RuntimeError("Quality report is already finalized")
        self.rows += 1
        self.accepted += int(decision.accepted)
        self.rejected += int(not decision.accepted)
        for issue in decision.issues:
            if issue.severity == "error":
                self.row_errors += 1
            else:
                self.warnings += 1
            self._issue(issue)

    def finish(self, content_digest: str, statistics: dict[str, Any]) -> None:
        """Apply complete-dataset gates and freeze a versioned report."""
        if self._report is not None:
            raise RuntimeError("Quality report is already finalized")
        final_issues = dataset_issues(self.rows, self.row_errors, self.spec)
        for issue in final_issues:
            self._issue(issue)
        self._report = {
            "version": 1,
            "complete": True,
            "passed": not final_issues,
            "spec_digest": self.spec.fingerprint,
            "content_digest": content_digest,
            "counts": {
                "rows": self.rows,
                "accepted": self.accepted,
                "rejected": self.rejected,
                "row_errors": self.row_errors,
                "warnings": self.warnings,
                "dataset_errors": len(final_issues),
                "issues": self.issue_count,
                "sampled_issues": len(self.samples),
                "omitted_issues": self.issue_count - len(self.samples),
            },
            "issues": self.samples,
            "dataset_issues": [issue.to_dict() for issue in final_issues],
            "rule_counts": dict(sorted(self.rule_counts.items())),
            "code_counts": dict(sorted(self.code_counts.items())),
            "statistics": statistics,
        }

    def to_dict(self) -> dict[str, Any]:
        """Return a detached report only after complete successful traversal."""
        if self._report is None:
            raise ValidationError(
                "Quality report is unavailable until the stream completes"
            )
        return parse_json(canonical_json(self._report))
