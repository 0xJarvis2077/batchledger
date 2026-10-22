"""Bounded local data ingestion without persistence or external services."""

from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.options import ReadOptions
from batchledger.ingest.reader import read_records
from batchledger.ingest.source import SourceInfo, fingerprint, inspect_source
from batchledger.ingest.archive import ArchiveMember
from batchledger.ingest.zip_reader import inspect_archive
from batchledger.ingest.profile import (
    ColumnProfile,
    DatasetProfile,
    ProfileOptions,
    profile_records,
)
from batchledger.ingest.schema import (
    FieldSchema,
    InferredSchema,
    infer_schema,
    schema_from_profile,
)

__all__ = [
    "IntakeError",
    "IntakeLimitError",
    "ReadOptions",
    "SourceInfo",
    "fingerprint",
    "inspect_source",
    "read_records",
    "ArchiveMember",
    "inspect_archive",
    "ColumnProfile",
    "DatasetProfile",
    "ProfileOptions",
    "profile_records",
    "FieldSchema",
    "InferredSchema",
    "infer_schema",
    "schema_from_profile",
]
