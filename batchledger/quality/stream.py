"""One-pass quality sessions with deterministic cleanup and exact reporting."""

from collections.abc import Iterable, Iterator
import hashlib
from pathlib import Path
from typing import Any

from batchledger.errors import ValidationError
from batchledger.quality.field_rules import FieldCheck
from batchledger.quality.record import snapshot_record
from batchledger.quality.relations import CompareCheck
from batchledger.quality.report import ReportBuilder
from batchledger.quality.spec import QualitySpec
from batchledger.quality.statistics import FieldStatistics
from batchledger.quality.types import Issue, RowDecision
from batchledger.quality.uniqueness import UniqueCheck, UniqueIndex


class QualityStream(Iterator[RowDecision]):
    """Iterate isolated row decisions; report becomes available only at EOF.

    Use as a context manager when stopping early so temporary indexes and an
    upstream generator are closed deterministically. The stream owns the input
    iterator for its lifetime, but never modifies input records.
    """

    def __init__(
        self,
        records: Iterable[dict[str, Any]],
        spec: QualitySpec,
        temporary_directory: Path | None = None,
    ):
        if not isinstance(spec, QualitySpec):
            raise ValidationError("spec must be a QualitySpec")
        self.spec = QualitySpec.from_dict(spec.to_dict())
        self._source = iter(records)
        self._index = UniqueIndex(self.spec.max_unique_values, temporary_directory)
        self._index_open = False
        self._status = "pending"
        self._rows = 0
        self._digest = hashlib.sha256()
        self._statistics = FieldStatistics(self.spec.max_field_stats)
        self._report = ReportBuilder(self.spec)
        self._checks = [self._compile(rule) for rule in self.spec.rules]
        self._allowed = (
            None if self.spec.allowed_fields is None else set(self.spec.allowed_fields)
        )

    @staticmethod
    def _compile(rule):
        if rule.kind == "unique":
            return UniqueCheck(rule)
        if rule.kind == "compare":
            return CompareCheck(rule)
        return FieldCheck(rule)

    def __iter__(self) -> "QualityStream":
        return self

    def __next__(self) -> RowDecision:
        if self._status in ("complete", "closed", "failed"):
            raise StopIteration
        if self._status == "pending":
            self._status = "running"
        try:
            try:
                value = next(self._source)
            except StopIteration:
                self._release()
                self._report.finish(
                    self._digest.hexdigest(), self._statistics.to_dict()
                )
                self._status = "complete"
                raise
            if self._rows >= self.spec.max_records:
                raise ValidationError("Quality max_records limit exceeded")
            record, payload = snapshot_record(value, self.spec.max_record_bytes)
            self._rows += 1
            self._digest.update(payload + b"\n")
            self._statistics.observe(record)
            issues: list[Issue] = []
            if self._allowed is not None and set(record) - self._allowed:
                issues.append(
                    Issue(
                        self._rows,
                        "$allowed_fields",
                        "unknown_fields",
                        "Record contains fields outside allowed_fields",
                    )
                )
            for check in self._checks:
                if isinstance(check, UniqueCheck):
                    if not self._index_open:
                        self._index.__enter__()
                        self._index_open = True
                    issue = check.check(record, self._rows, self._index)
                else:
                    issue = check.check(record, self._rows)
                if issue is not None:
                    issues.append(issue)
            accepted = not any(issue.severity == "error" for issue in issues)
            decision = RowDecision(self._rows, record, accepted, tuple(issues))
            self._report.observe(decision)
            return decision
        except StopIteration:
            raise
        except BaseException:
            self._status = "failed"
            self._release()
            raise

    def _release(self) -> None:
        self._index.close()
        self._index_open = False
        close = getattr(self._source, "close", None)
        if close is not None:
            close()

    def close(self) -> None:
        """Abort early traversal without manufacturing a complete report."""
        if self._status not in ("complete", "failed", "closed"):
            self._status = "closed"
            self._release()

    @property
    def report(self) -> dict[str, Any]:
        """A complete, detached report; partial results cannot claim success."""
        if self._status != "complete":
            raise ValidationError(
                "Quality report is unavailable until the stream completes"
            )
        return self._report.to_dict()

    @property
    def status(self) -> str:
        return self._status

    def __enter__(self) -> "QualityStream":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


def validate_iter(
    records: Iterable[dict[str, Any]],
    spec: QualitySpec,
    *,
    temporary_directory: Path | None = None,
) -> QualityStream:
    """Create a one-pass session; callers can stream decisions to their own sink."""
    return QualityStream(records, spec, temporary_directory)
