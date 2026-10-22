"""Materialized quality API for bounded batches and command-line adapters."""

from collections.abc import Iterable
from typing import Any

from batchledger.quality.spec import QualitySpec
from batchledger.quality.stream import validate_iter
from batchledger.quality.types import QualityResult


def validate_records(
    records: Iterable[dict[str, Any]], spec: QualitySpec
) -> QualityResult:
    """Evaluate the complete batch and separate accepted and rejected snapshots.

    No result is returned if iteration, record validation or a hard resource cap
    fails. A failed quality gate is instead represented by report.passed=false,
    because the complete dataset was evaluated successfully. Call validate_iter
    for a streaming sink when materializing both partitions is undesirable.
    """
    result = QualityResult()
    with validate_iter(records, spec) as stream:
        for decision in stream:
            target = result.accepted if decision.accepted else result.rejected
            target.append(decision.record)
        result.report = stream.report
    return result


def summarize_report(report: dict[str, Any]) -> str:
    """Render a compact deterministic human summary of a complete report."""
    counts = report["counts"]
    status = "PASS" if report["passed"] else "FAIL"
    lines = [
        f"Quality gate: {status}",
        f"Rows: {counts['rows']} (accepted {counts['accepted']}, rejected {counts['rejected']})",
        f"Row errors: {counts['row_errors']}; warnings: {counts['warnings']}",
        f"Dataset gate errors: {counts['dataset_errors']}",
        f"Issue sample: {counts['sampled_issues']} of {counts['issues']}",
        f"Specification SHA-256: {report['spec_digest']}",
        f"Input SHA-256: {report['content_digest']}",
    ]
    for issue in report["dataset_issues"]:
        lines.append(f"  {issue['code']}: {issue['message']}")
    if report["statistics"]["truncated"]:
        lines.append("Field statistics are truncated by max_field_stats.")
    return "\n".join(lines) + "\n"
