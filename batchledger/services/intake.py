"""Snapshot a source before parsing so provenance identifies the actual bytes."""

from dataclasses import asdict, replace
import hashlib
from pathlib import Path
import tempfile

from batchledger.errors import IntegrityError, ValidationError
from batchledger.ingest import ReadOptions, inspect_source, read_records
from batchledger.storage.catalog import Catalog
from batchledger.storage.models import Dataset


def import_source(
    catalog: Catalog, label: str, path: Path, options: ReadOptions | None = None
) -> Dataset:
    """Read only a checked temporary copy, then atomically store all parsed rows.

    We intentionally pay for a bounded local copy: parsing a mutable original file
    could otherwise associate one fingerprint with a different record stream.
    Only the basename, byte hash and explicit parser policy enter provenance.
    """
    selected = options or ReadOptions()
    path = Path(path)
    source = inspect_source(path, selected)
    with tempfile.TemporaryDirectory(prefix="batchledger-intake-") as folder:
        snapshot = Path(folder) / "input"
        copied = 0
        hasher = hashlib.sha256()
        with path.open("rb") as reader, snapshot.open("wb") as writer:
            while chunk := reader.read(65536):
                copied += len(chunk)
                if copied > selected.max_file_bytes:
                    raise ValidationError(
                        "source grew beyond the configured byte limit"
                    )
                writer.write(chunk)
                hasher.update(chunk)
        if copied != source.size_bytes or hasher.hexdigest() != source.sha256:
            raise IntegrityError(
                "source changed before its intake snapshot was complete"
            )
        parsing = replace(selected, format=source.format)
        records = read_records(snapshot, parsing)
        try:
            return catalog.put(
                label,
                records,
                {
                    "kind": "intake",
                    "source": asdict(source),
                    "read_options": asdict(selected),
                },
            )
        finally:
            records.close()
