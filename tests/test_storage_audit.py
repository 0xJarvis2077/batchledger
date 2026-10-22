from pathlib import Path
import tempfile
import unittest

from batchledger.errors import IntegrityError
from batchledger.storage.audit import append_event, read_events, verify_chain
from batchledger.storage.database import Database


class AuditTests(unittest.TestCase):
    def test_empty_and_paged_chain(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            Database(Path(folder) / "db") as database,
        ):
            self.assertEqual(verify_chain(database.connection)["events"], 0)
            with database.transaction() as connection:
                for number in range(4):
                    append_event(connection, "test.event", {"number": number})
            self.assertEqual(verify_chain(database.connection)["events"], 4)
            events = read_events(database.connection, after=1, limit=2)
            self.assertEqual([event["sequence"] for event in events], [2, 3])
            self.assertEqual(events[0]["payload"], {"number": 1})

    def test_detects_edit_and_deletion(self):
        for sql in (
            "UPDATE audit SET payload='{}' WHERE sequence=2",
            "DELETE FROM audit WHERE sequence=1",
        ):
            with (
                tempfile.TemporaryDirectory() as folder,
                Database(Path(folder) / "db") as database,
            ):
                with database.transaction() as connection:
                    append_event(connection, "test.event", {"a": 1})
                    append_event(connection, "test.event", {"b": 2})
                database.connection.execute(sql)
                with self.assertRaises(IntegrityError):
                    verify_chain(database.connection)

    def test_event_rolls_back_with_transaction(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            Database(Path(folder) / "db") as database,
        ):
            with self.assertRaises(RuntimeError):
                with database.transaction() as connection:
                    append_event(connection, "test.event", {})
                    raise RuntimeError("abort")
            self.assertEqual(verify_chain(database.connection)["events"], 0)
