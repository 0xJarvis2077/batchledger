"""Bounded local data ingestion without persistence or external services."""

from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.options import ReadOptions
from batchledger.ingest.reader import read_records
from batchledger.ingest.source import SourceInfo, fingerprint, inspect_source

__all__ = [
    "IntakeError", "IntakeLimitError", "ReadOptions", "SourceInfo",
    "fingerprint", "inspect_source", "read_records",
]
