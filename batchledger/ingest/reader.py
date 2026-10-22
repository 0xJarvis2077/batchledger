"""Public path-based dispatch; adapters own parsing and this layer owns handles."""

from collections.abc import Generator
from pathlib import Path

from batchledger.ingest.csv_reader import csv_records
from batchledger.ingest.errors import IntakeError
from batchledger.ingest.json_reader import json_records, jsonl_records
from batchledger.ingest.options import ReadOptions
from batchledger.ingest.source import detect_format, validate_source
from batchledger.ingest.streams import text_stream
from batchledger.ingest.zip_reader import zip_records


def read_records(
    path: Path, options: ReadOptions | None = None
) -> Generator[dict, None, None]:
    """Lazily read records; close the generator when stopping before exhaustion.

    The iterator owns its file. Use ``contextlib.closing`` when a consumer may
    abandon it, so ownership remains explicit on all supported Python runtimes.
    """
    options = options or ReadOptions()
    validate_source(path, options)
    format_name = detect_format(path, options.format)
    if format_name == "zip":
        yield from zip_records(path, options)
        return
    if options.archive_member is not None:
        raise IntakeError(
            "archive_member is only valid for ZIP inputs", source=path.name
        )
    adapters = {"csv": csv_records, "jsonl": jsonl_records, "json": json_records}
    if format_name not in adapters:
        raise IntakeError("this format adapter is not available", source=path.name)
    limit = options.max_file_bytes
    if format_name == "json":
        limit = min(limit, options.max_json_bytes)
    try:
        with text_stream(
            path.open("rb"), limit=limit, encoding=options.encoding, source=path.name
        ) as text:
            yield from adapters[format_name](text, options, path.name)
    except OSError as exc:
        raise IntakeError("source cannot be read", source=path.name) from exc
