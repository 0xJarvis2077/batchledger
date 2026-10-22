from pathlib import Path
import sqlite3
import tempfile
import unittest

from batchledger.errors import ConflictError, IntegrityError
from batchledger.storage.database import Database


class DatabaseTests(unittest.TestCase):
    def test_initialize_reopen_and_integrity(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.db"
            with Database(path) as database:
                database.check()
                self.assertEqual(
                    database.connection.execute("PRAGMA user_version").fetchone()[0], 1
                )
            with Database(path) as database:
                database.check()

    def test_rollback_and_nested_transaction_rejection(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            Database(Path(folder) / "db") as database,
        ):
            with self.assertRaises(RuntimeError):
                with database.transaction() as conn:
                    conn.execute("CREATE TABLE temporary_work (id INTEGER)")
                    raise RuntimeError("fail")
            self.assertIsNone(
                database.connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='temporary_work'"
                ).fetchone()
            )
            with database.transaction():
                with self.assertRaises(ConflictError):
                    with database.transaction():
                        pass

    def test_rejects_future_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db"
            connection = sqlite3.connect(path)
            connection.execute("PRAGMA user_version=99")
            connection.close()
            with self.assertRaises(IntegrityError):
                Database(path)

    def test_closed_database_rejects_new_transaction(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Database(Path(folder) / "db")
            database.close()
            database.close()
            with self.assertRaises(ConflictError):
                with database.transaction():
                    pass
