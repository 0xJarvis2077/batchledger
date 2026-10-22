"""Consistent SQLite snapshots and no-overwrite workspace restoration."""

import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from batchledger.errors import ConflictError, IntegrityError, NotFoundError
from batchledger.storage.atomic import write_text
from batchledger.storage.config import WorkspaceConfig
from batchledger.storage.database import Database
from batchledger.storage.schema import validate_structure
from batchledger.storage.workspace import Workspace


def file_hash(path: Path) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def check_snapshot(path: Path) -> dict:
    """Open a supplied snapshot in read-only mode and validate its structure."""
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise NotFoundError("snapshot must be an existing regular file")
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise IntegrityError("snapshot has live WAL pages; create a backup first")
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
        try:
            if connection.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise IntegrityError("snapshot must use standalone DELETE journal mode")
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise IntegrityError("snapshot database is damaged")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version != 1:
                raise IntegrityError(f"unsupported snapshot schema: {version}")
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise IntegrityError("snapshot references missing rows")
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"datasets", "records", "aliases", "audit"}.issubset(tables):
                raise IntegrityError("snapshot is missing catalog tables")
            validate_structure(connection)
            count = connection.execute("SELECT COUNT(*) FROM datasets").fetchone()[0]
            return {
                "schema_version": version,
                "datasets": count,
                "sha256": file_hash(path),
                "bytes": path.stat().st_size,
            }
        finally:
            connection.close()
    except sqlite3.DatabaseError as exc:
        raise IntegrityError("snapshot is not a readable catalog") from exc


def backup_catalog(database: Database, destination: Path) -> dict:
    """Use SQLite's online backup API, including committed WAL pages."""
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise ConflictError("backup destination already exists")
    if destination == database.path.absolute():
        raise ConflictError("backup destination is the active catalog")
    if database.connection.in_transaction:
        raise ConflictError("cannot back up during an active transaction")
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".snapshot-", dir=destination.parent
    )
    os.close(descriptor)
    staging = Path(temporary)
    try:
        target = sqlite3.connect(staging)
        try:
            database.connection.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
        finally:
            target.close()
        result = check_snapshot(staging)
        with staging.open("rb") as stream:
            os.fsync(stream.fileno())
        try:
            os.link(staging, destination)
        except FileExistsError as exc:
            raise ConflictError("backup destination was created concurrently") from exc
        return result
    finally:
        staging.unlink(missing_ok=True)


def restore_workspace(
    snapshot: Path,
    destination: Path,
    config: WorkspaceConfig | None = None,
    expected_sha256: str | None = None,
) -> Workspace:
    """Restore to a fresh directory; failure leaves no partial destination.

    The caller must stop changing the input snapshot. Its checksum is checked
    again after copying, and the copy is structurally checked before publication.
    """
    snapshot = Path(snapshot)
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise ConflictError("restore destination must not exist")
    expected = check_snapshot(snapshot)["sha256"]
    if expected_sha256 is not None and expected != expected_sha256:
        raise IntegrityError("snapshot checksum does not match expected value")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=destination.parent))
    try:
        copied = staging / "catalog.sqlite3"
        shutil.copyfile(snapshot, copied)
        if check_snapshot(copied)["sha256"] != expected:
            raise IntegrityError("snapshot changed during restoration")
        write_text(staging / "workspace.json", (config or WorkspaceConfig()).to_json())
        with Database(copied, config) as database:
            database.check()
        if destination.exists():
            raise ConflictError("restore destination was created concurrently")
        staging.rename(destination)
        return Workspace(destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
