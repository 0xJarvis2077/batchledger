"""Declarative, deterministic quality checks for finite JSON records."""

from batchledger.quality.spec import QualitySpec
from batchledger.quality.stream import QualityStream, validate_iter
from batchledger.quality.types import Issue, QualityResult, RowDecision
from batchledger.quality.service import summarize_report, validate_records

__all__ = [
    "Issue",
    "QualityResult",
    "QualitySpec",
    "QualityStream",
    "RowDecision",
    "summarize_report",
    "validate_iter",
    "validate_records",
]
