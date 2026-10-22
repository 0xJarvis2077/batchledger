"""Source inspection and stable byte identities without reading outside a path."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat

from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.options import ReadOptions


@dataclass(frozen=True)
class SourceInfo:
    """Metadata about one local regular file; digest is of original bytes."""

    name: str
    format: str
    size_bytes: int
    sha256: str


def detect_format(path: Path, explicit: str | None = None) -> str:
    """Resolve a supported format without guessing from potentially private data."""
    if explicit is not None:
        return explicit
    extension = path.suffix.lower()
    aliases = {
        ".csv": "csv",
        ".jsonl": "jsonl",
        ".ndjson": "jsonl",
        ".json": "json",
        ".zip": "zip",
    }
    try:
        return aliases[extension]
    except KeyError as exc:
        raise IntakeError(
            "unsupported source extension; specify format explicitly", source=path.name
        ) from exc


def validate_source(path: Path, options: ReadOptions) -> int:
    """Reject special files and oversized inputs before opening their contents."""
    try:
        metadata = path.stat()
    except OSError as exc:
        raise IntakeError("source cannot be inspected", source=path.name) from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise IntakeError("source must be a regular file", source=path.name)
    if metadata.st_size > options.max_file_bytes:
        raise IntakeLimitError("source exceeds byte limit", source=path.name)
    return metadata.st_size


def fingerprint(path: Path, options: ReadOptions | None = None) -> str:
    """Hash a bounded file and detect changes during the read using stat metadata."""
    options = options or ReadOptions()
    validate_source(path, options)
    digest = hashlib.sha256()
    consumed = 0
    try:
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            while chunk := stream.read(64 * 1024):
                consumed += len(chunk)
                if consumed > options.max_file_bytes:
                    raise IntakeLimitError(
                        "source exceeds byte limit", source=path.name
                    )
                digest.update(chunk)
            after = os.fstat(stream.fileno())
    except OSError as exc:
        raise IntakeError("source cannot be read", source=path.name) from exc
    first_signature = (before.st_size, before.st_mtime_ns, before.st_ino)
    last_signature = (after.st_size, after.st_mtime_ns, after.st_ino)
    if first_signature != last_signature or consumed != after.st_size:
        raise IntakeError(
            "source changed while computing fingerprint", source=path.name
        )
    return digest.hexdigest()


def inspect_source(path: Path, options: ReadOptions | None = None) -> SourceInfo:
    """Return an auditable identity; caller decides how to persist provenance."""
    options = options or ReadOptions()
    size = validate_source(path, options)
    return SourceInfo(
        path.name, detect_format(path, options.format), size, fingerprint(path, options)
    )
