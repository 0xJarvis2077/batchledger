"""Explicit SQLite connection and transaction lifecycle."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator

from batchledger.errors import ConflictError, IntegrityError
from batchledger.storage.config import WorkspaceConfig
from batchledger.storage.schema import migrate, validate_structure


class Database:
    """One connection per owner thread; processes coordinate through SQLite WAL."""

    def __init__(self, path: Path, config: WorkspaceConfig | None = None) -> None:
        self.path = Path(path)
        self.config = config or WorkspaceConfig()
        if self.path.is_symlink():
            raise ConflictError("catalog path must not be a symbolic link")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(
            self.path,
            isolation_level=None,
            timeout=self.config.busy_timeout_ms / 1000,
        )
        self.connection.row_factory = sqlite3.Row
        self.closed = False
        try:
            self.connection.execute("PRAGMA foreign_keys = ON")
            self.connection.execute("PRAGMA journal_mode = WAL")
            self.connection.execute("PRAGMA synchronous = FULL")
            migrate(self.connection)
            validate_structure(self.connection)
        except sqlite3.DatabaseError as exc:
            self.close()
            code = getattr(exc, "sqlite_errorcode", 0) & 255
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise ConflictError("catalog is busy; retry later") from exc
            raise IntegrityError(
                "catalog cannot be opened as a valid SQLite database"
            ) from exc
        except BaseException:
            self.close()
            raise

    @contextmanager
    def transaction(self, write: bool = True) -> Iterator[sqlite3.Connection]:
        """Hold a consistent snapshot; rollback on every kind of interrupted work."""
        if self.closed:
            raise ConflictError("catalog is closed")
        if self.connection.in_transaction:
            raise ConflictError("nested catalog transactions are not supported")
        try:
            self.connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        except sqlite3.OperationalError as exc:
            raise ConflictError("catalog is busy or unavailable; retry later") from exc
        try:
            yield self.connection
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise

    def check(self) -> None:
        """Run SQLite page and foreign-key checks before trusting a backup."""
        result = self.connection.execute("PRAGMA integrity_check").fetchall()
        if [row[0] for row in result] != ["ok"]:
            raise IntegrityError("SQLite integrity check failed")
        if self.connection.execute("PRAGMA foreign_key_check").fetchone():
            raise IntegrityError("catalog contains broken foreign keys")

    def close(self) -> None:
        if not self.closed:
            self.connection.close()
            self.closed = True

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
