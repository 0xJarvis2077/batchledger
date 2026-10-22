"""Public path-based dispatch; adapters own parsing and this layer owns handles."""

from collections.abc import Iterator
from pathlib import Path

from batchledger.ingest.csv_reader import csv_records
from batchledger.ingest.errors import IntakeError
from batchledger.ingest.options import ReadOptions
from batchledger.ingest.source import detect_format, validate_source
from batchledger.ingest.streams import text_stream


def read_records(path: Path, options: ReadOptions | None = None) -> Iterator[dict]:
    """Lazily read records; close the generator when stopping before exhaustion.

    The iterator owns its file. Use ``contextlib.closing`` when a consumer may
    abandon it, so ownership remains explicit on all supported Python runtimes.
    """
    options = options or ReadOptions()
    validate_source(path, options)
    format_name = detect_format(path, options.format)
    if format_name != "csv":
        raise IntakeError("this format adapter is not available", source=path.name)
    try:
        with text_stream(path.open("rb"), limit=options.max_file_bytes,
                         encoding=options.encoding, source=path.name) as text:
            yield from csv_records(text, options, path.name)
    except OSError as exc:
        raise IntakeError("source cannot be read", source=path.name) from exc
