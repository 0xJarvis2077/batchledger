"""Dataset-level gates evaluated only after a complete input traversal."""

from batchledger.quality.spec import QualitySpec
from batchledger.quality.types import Issue


def dataset_issues(total_rows: int, row_errors: int, spec: QualitySpec) -> list[Issue]:
    """Report count and error-budget violations without rewriting row decisions.

    The default error budget is zero. An explicit max_errors permits a bounded
    number of row error observations while those rows remain quarantined.
    """
    issues: list[Issue] = []
    if total_rows < spec.min_rows:
        issues.append(
            Issue(None, "$row_count", "min_rows", "Dataset is below minimum row count")
        )
    if spec.max_rows is not None and total_rows > spec.max_rows:
        issues.append(
            Issue(None, "$row_count", "max_rows", "Dataset exceeds maximum row count")
        )
    budget = 0 if spec.max_errors is None else spec.max_errors
    if row_errors > budget:
        issues.append(
            Issue(
                None,
                "$error_budget",
                "error_budget",
                "Row errors exceed the permitted budget",
            )
        )
    return issues
