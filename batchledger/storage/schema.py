"""Versioned catalog schema, with a forward-version guard."""

import sqlite3

from batchledger.errors import IntegrityError

SCHEMA_VERSION = 1

STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS datasets (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL,
        row_count INTEGER NOT NULL CHECK(row_count >= 0),
        content_hash TEXT NOT NULL,
        metadata TEXT NOT NULL,
        parent_id TEXT REFERENCES datasets(id)
    )""",
    """CREATE TABLE IF NOT EXISTS records (
        dataset_id TEXT NOT NULL REFERENCES datasets(id),
        ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
        payload TEXT NOT NULL,
        digest TEXT NOT NULL,
        PRIMARY KEY(dataset_id, ordinal)
    )""",
    """CREATE TABLE IF NOT EXISTS aliases (
        name TEXT PRIMARY KEY,
        dataset_id TEXT NOT NULL REFERENCES datasets(id),
        revision INTEGER NOT NULL CHECK(revision > 0),
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS audit (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        event TEXT NOT NULL,
        payload TEXT NOT NULL,
        created_at TEXT NOT NULL,
        previous_hash TEXT NOT NULL,
        hash TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS datasets_name ON datasets(name, created_at, id)",
    "CREATE INDEX IF NOT EXISTS datasets_parent ON datasets(parent_id)",
)


def validate_structure(connection: sqlite3.Connection) -> None:
    """Compare core table shapes with the authoritative schema declarations."""
    expected = sqlite3.connect(":memory:")
    try:
        for statement in STATEMENTS:
            expected.execute(statement)
        for table in ("datasets", "records", "aliases", "audit"):
            for pragma in ("table_info", "foreign_key_list"):
                query = f"PRAGMA {pragma}({table})"
                actual_rows = [tuple(row) for row in connection.execute(query)]
                expected_rows = [tuple(row) for row in expected.execute(query)]
                if actual_rows != expected_rows:
                    raise IntegrityError(f"catalog schema mismatch in {table}")
    finally:
        expected.close()


def migrate(connection: sqlite3.Connection) -> None:
    """Initialize schema as one transaction; never overwrite a future schema."""
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise IntegrityError(
            f"catalog version {version} is newer than supported {SCHEMA_VERSION}"
        )
    if version == SCHEMA_VERSION:
        return
    connection.execute("BEGIN IMMEDIATE")
    try:
        for statement in STATEMENTS:
            connection.execute(statement)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
