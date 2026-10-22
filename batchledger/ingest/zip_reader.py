"""Stream admitted archive members through the same bounded format adapters."""

from collections.abc import Iterator
from pathlib import Path
import zlib
from zipfile import BadZipFile, ZipFile

from batchledger.ingest.archive import (
    ArchiveMember,
    admit_members,
    check_directory_budget,
)
from batchledger.ingest.csv_reader import csv_records
from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.json_reader import json_records, jsonl_records
from batchledger.ingest.options import ReadOptions
from batchledger.ingest.source import validate_source
from batchledger.ingest.streams import text_stream


def inspect_archive(
    path: Path, options: ReadOptions | None = None
) -> tuple[ArchiveMember, ...]:
    """Inspect safe metadata only; this does not validate record syntax or CRCs."""
    options = options or ReadOptions()
    validate_source(path, options)
    try:
        check_directory_budget(path, options)
        with ZipFile(path) as archive:
            return tuple(admit_members(archive, options, path.name))
    except (OSError, BadZipFile, zlib.error, NotImplementedError) as exc:
        raise IntakeError("ZIP archive cannot be read", source=path.name) from exc


def zip_records(path: Path, options: ReadOptions) -> Iterator[dict]:
    """Read members in stable path order with a single archive-wide row budget."""
    adapters = {"csv": csv_records, "jsonl": jsonl_records, "json": json_records}
    count = 0
    try:
        check_directory_budget(path, options)
        with ZipFile(path) as archive:
            members = admit_members(archive, options, path.name)
            for member in members:
                source = f"{path.name}!{member.name}"
                limit = options.max_file_bytes
                if member.format == "json":
                    limit = min(limit, options.max_json_bytes)
                with text_stream(
                    archive.open(member.name),
                    limit=limit,
                    encoding=options.encoding,
                    source=source,
                ) as text:
                    for record in adapters[member.format](text, options, source):
                        count += 1
                        if count > options.max_rows:
                            raise IntakeLimitError(
                                "archive exceeds row limit", source=path.name
                            )
                        yield record
    except (OSError, BadZipFile, zlib.error, NotImplementedError, RuntimeError) as exc:
        raise IntakeError(
            "ZIP member cannot be read or verified", source=path.name
        ) from exc
