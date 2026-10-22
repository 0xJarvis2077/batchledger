"""Disk-backed, run-local first-occurrence indexes for composite uniqueness."""

from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.quality.types import Issue, Rule


class UniqueIndex:
    """Own a temporary SQLite index shared by all unique rules in one run.

    Original canonical keys, rather than hashes alone, are stored to avoid a
    collision changing the decision. The size cap counts distinct rule/key pairs.
    Records are never stored, and closing the context removes its temporary files.
    """

    def __init__(self, maximum: int, directory: Path | None = None):
        if type(maximum) is not int or maximum < 1:
            raise ValidationError("Unique index maximum must be a positive integer")
        self.maximum = maximum
        self.count = 0
        self.directory = directory
        self._temporary: tempfile.TemporaryDirectory | None = None
        self._connection: sqlite3.Connection | None = None

    def __enter__(self) -> "UniqueIndex":
        if self._connection is not None:
            raise RuntimeError("UniqueIndex context is already open")
        self.count = 0
        self._temporary = tempfile.TemporaryDirectory(
            prefix="batchledger-quality-",
            dir=self.directory,
        )
        try:
            self._connection = sqlite3.connect(
                Path(self._temporary.name) / "keys.sqlite"
            )
            self._connection.execute("PRAGMA journal_mode=OFF")
            self._connection.execute("PRAGMA synchronous=OFF")
            self._connection.execute("PRAGMA cache_size=-1024")
            self._connection.execute(
                "CREATE TABLE seen (rule TEXT NOT NULL, key TEXT NOT NULL, "
                "first_row INTEGER NOT NULL, PRIMARY KEY(rule, key)) WITHOUT ROWID"
            )
        except BaseException:
            self.close()
            raise
        return self

    def observe(self, rule_id: str, key: str, row: int) -> int | None:
        """Return the first occurrence on duplicates; otherwise insert atomically."""
        if self._connection is None:
            raise RuntimeError("UniqueIndex must be used in a context manager")
        previous = self._connection.execute(
            "SELECT first_row FROM seen WHERE rule=? AND key=?",
            (rule_id, key),
        ).fetchone()
        if previous is not None:
            return previous[0]
        if self.count >= self.maximum:
            raise ValidationError("Quality unique-value limit exceeded")
        self._connection.execute(
            "INSERT INTO seen(rule, key, first_row) VALUES (?, ?, ?)",
            (rule_id, key, row),
        )
        self.count += 1
        return None

    def close(self) -> None:
        """Release the database before removing its directory; safe to repeat."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


class UniqueCheck:
    """Compare literal field tuples against their first input occurrence."""

    def __init__(self, rule: Rule):
        self.rule = rule
        self.options = rule.options()
        self.fields = tuple(self.options["fields"])

    def check(
        self, record: dict[str, Any], row: int, index: UniqueIndex
    ) -> Issue | None:
        missing_or_null = any(
            name not in record or record[name] is None for name in self.fields
        )
        if missing_or_null and self.options.get("ignore_null", True):
            return None
        # Explicit presence markers distinguish absent fields from JSON null.
        values = [
            [name, "value", record[name]] if name in record else [name, "missing"]
            for name in self.fields
        ]
        previous = index.observe(self.rule.id, canonical_json(values), row)
        if previous is None:
            return None
        return Issue(
            row,
            self.rule.id,
            "unique",
            "Composite key appeared earlier",
            self.rule.severity,
            None,
            previous,
        )
