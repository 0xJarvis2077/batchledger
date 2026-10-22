"""Bounded byte streams and canonical JSONL interchange."""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
import hashlib
from pathlib import Path
import tempfile
from typing import IO

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage.identifiers import object_value
from batchledger.delivery.options import BundleLimits


@contextmanager
def stable_snapshot(path: Path, maximum: int) -> Iterator[tuple[IO[bytes], dict]]:
    """Own a bounded private copy so verification and identity use identical bytes.

    The source may change while it is copied; the resulting snapshot is still the
    sole byte sequence subsequently verified and hashed. No source path is reopened
    after admission, and the unnamed temporary file is closed on every exit path.
    """
    hasher = hashlib.sha256()
    size = 0
    with tempfile.TemporaryFile(mode="w+b") as snapshot:
        with path.open("rb") as source:
            while chunk := source.read(min(1024 * 1024, maximum - size + 1)):
                size += len(chunk)
                if size > maximum:
                    raise IntegrityError(
                        "Bundle exceeds archive byte limit while snapshotting"
                    )
                snapshot.write(chunk)
                hasher.update(chunk)
        snapshot.seek(0)
        yield snapshot, {"sha256": hasher.hexdigest(), "bytes": size}


def write_chunks(path: Path, chunks: Iterable[bytes], maximum: int) -> dict:
    """Write a private staging file, hashing actual bytes with a hard cap."""
    hasher = hashlib.sha256()
    size = 0
    source = iter(chunks)
    try:
        with path.open("xb") as stream:
            for chunk in source:
                size += len(chunk)
                if size > maximum:
                    raise ValidationError("Delivery member exceeds its byte limit")
                stream.write(chunk)
                hasher.update(chunk)
    finally:
        close = getattr(source, "close", None)
        if close is not None:
            close()
    return {"sha256": hasher.hexdigest(), "bytes": size}


def read_jsonl(stream: IO[bytes], limits: BundleLimits) -> Iterator[dict]:
    """Read canonical newline-terminated JSON objects with bounded line size."""
    count = 0
    while True:
        raw = stream.readline(limits.max_record_bytes + 2)
        if not raw:
            return
        if len(raw) > limits.max_record_bytes + 1:
            raise IntegrityError("Bundle record exceeds its byte limit")
        if not raw.endswith(b"\n"):
            raise IntegrityError("Bundle JSONL records must end with LF")
        if count >= limits.max_rows:
            raise IntegrityError("Bundle row limit exceeded")
        try:
            record = parse_json(raw[:-1].decode("utf-8"))
            object_value(record)
            canonical = canonical_json(record).encode("utf-8") + b"\n"
        except (ValidationError, UnicodeError) as exc:
            raise IntegrityError(
                f"Invalid bundle record at row {count + 1}: {exc}"
            ) from exc
        if canonical != raw:
            raise IntegrityError(
                f"Bundle record at row {count + 1} is not canonical JSON"
            )
        count += 1
        yield record


def file_summary(path: Path, maximum: int | None = None) -> dict:
    hasher = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            if maximum is not None and size > maximum:
                raise ValidationError("Delivery archive exceeds its byte limit")
            hasher.update(chunk)
    return {"sha256": hasher.hexdigest(), "bytes": size}
