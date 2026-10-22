"""Temporary disk indexes for deterministic, bounded version comparisons."""

from dataclasses import asdict, dataclass
from pathlib import Path
import sqlite3
import tempfile

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.storage.identifiers import integer, object_value


@dataclass(frozen=True)
class DiffLimits:
    """Logical payload limits; SQLite adds bounded index/storage overhead."""

    max_rows: int = 1_000_000
    max_record_bytes: int = 1_048_576
    max_key_bytes: int = 65_536
    max_index_bytes: int = 512 * 1024 * 1024
    max_sample_bytes: int = 1_048_576

    def __post_init__(self) -> None:
        for field, value in asdict(self).items():
            integer(value, field, 1)


class DiffIndex:
    """Own two strict unique-key tables and remove them on every exit path."""

    def __init__(self, limits: DiffLimits, directory: Path | None = None):
        self.limits = limits
        self.directory = directory
        self.connection: sqlite3.Connection | None = None
        self._temporary: tempfile.TemporaryDirectory | None = None
        self.bytes = 0
        self.rows = {"left_rows": 0, "right_rows": 0}

    def __enter__(self) -> "DiffIndex":
        if self.connection is not None:
            raise RuntimeError("DiffIndex is already open")
        self.bytes = 0
        self.rows = {"left_rows": 0, "right_rows": 0}
        self._temporary = tempfile.TemporaryDirectory(
            prefix="batchledger-diff-", dir=self.directory
        )
        try:
            self.connection = sqlite3.connect(
                Path(self._temporary.name) / "index.sqlite"
            )
            self.connection.execute("PRAGMA journal_mode=OFF")
            self.connection.execute("PRAGMA synchronous=OFF")
            self.connection.execute("PRAGMA cache_size=-2048")
            for table in ("left_rows", "right_rows"):
                self.connection.execute(
                    f"CREATE TABLE {table}(key TEXT PRIMARY KEY, payload TEXT NOT NULL) WITHOUT ROWID"
                )
        except BaseException:
            self.close()
            raise
        return self

    def add(self, side: str, record: dict, keys: list[str]) -> None:
        """Index one canonical record, rejecting missing or duplicate business keys."""
        if self.connection is None:
            raise RuntimeError("DiffIndex requires a context manager")
        if side not in self.rows:
            raise ValidationError("Unknown comparison side")
        if self.rows[side] >= self.limits.max_rows:
            raise ValidationError("Diff row limit exceeded")
        object_value(record)
        if any(field not in record for field in keys):
            raise ValidationError(
                f"Diff key is missing from {side} row {self.rows[side] + 1}"
            )
        key = canonical_json([record[field] for field in keys])
        payload = canonical_json(record)
        key_bytes = len(key.encode("utf-8"))
        payload_bytes = len(payload.encode("utf-8"))
        if key_bytes > self.limits.max_key_bytes:
            raise ValidationError("Diff key exceeds byte limit")
        if payload_bytes > self.limits.max_record_bytes:
            raise ValidationError("Diff record exceeds byte limit")
        if self.bytes + key_bytes + payload_bytes > self.limits.max_index_bytes:
            raise ValidationError("Diff logical index byte limit exceeded")
        try:
            self.connection.execute(
                f"INSERT INTO {side}(key,payload) VALUES(?,?)", (key, payload)
            )
        except sqlite3.IntegrityError as exc:
            raise ValidationError(
                f"Duplicate comparison key in {side} at row {self.rows[side] + 1}"
            ) from exc
        self.rows[side] += 1
        self.bytes += key_bytes + payload_bytes

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None

    def __exit__(self, *args: object) -> None:
        self.close()
