from pathlib import Path
import tempfile
import unittest

from batchledger.errors import IntegrityError
from batchledger.storage.database import Database
from batchledger.storage.datasets import DatasetRepository


class DatasetIntegrityTests(unittest.TestCase):
    def test_detects_payload_count_and_identity_tampering(self):
        changes = [
            ("UPDATE records SET payload='{}' WHERE ordinal=0", ()),
            ("DELETE FROM records WHERE ordinal=0", ()),
            ("UPDATE datasets SET row_count=999", ()),
            ("UPDATE datasets SET metadata='{}'", ()),
            ("UPDATE datasets SET content_hash='wrong'", ()),
        ]
        for sql, args in changes:
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as folder:
                with Database(Path(folder) / "db") as database:
                    repository = DatasetRepository(database)
                    item = repository.put(
                        "test", [{"a": 1}, {"b": 2}], {"source": "fixture"}
                    )
                    database.connection.execute(sql, args)
                    with self.assertRaises(IntegrityError):
                        repository.verify(item.id)

    def test_rollback_on_keyboard_interrupt(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            Database(Path(folder) / "db") as database,
        ):
            repository = DatasetRepository(database)

            def rows():
                yield {"a": 1}
                raise KeyboardInterrupt()

            with self.assertRaises(KeyboardInterrupt):
                repository.put("test", rows())
            self.assertEqual(repository.list(), [])
