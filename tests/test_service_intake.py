from dataclasses import asdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from batchledger.errors import BatchLedgerError, IntegrityError
from batchledger.ingest import ReadOptions, inspect_source
from batchledger.services.intake import import_source
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace


class PersistentIntakeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        Workspace.initialize(self.root / "workspace")
        self.catalog = Catalog(self.root / "workspace")
        self.addCleanup(self.catalog.close)

    def test_csv_import_records_original_byte_identity(self):
        source = self.root / "sample.csv"
        source.write_text('id,name\n1,alpha\n2,"line\nbreak"\n', encoding="utf-8")
        expected = inspect_source(source)
        item = import_source(self.catalog, "raw", source)
        self.assertEqual(item.metadata["source"], asdict(expected))
        self.assertEqual(
            list(self.catalog.records(item.id)),
            [{"id": "1", "name": "alpha"}, {"id": "2", "name": "line\nbreak"}],
        )
        self.assertEqual(import_source(self.catalog, "raw", source).id, item.id)
        self.assertEqual(self.catalog.summary()["datasets"], 1)
        self.assertNotIn(str(self.root), str(item.metadata))

    def test_bad_late_record_rolls_back_every_row(self):
        source = self.root / "bad.jsonl"
        source.write_text('{"a":1}\n{"b":2}\n{bad}\n', encoding="utf-8")
        with self.assertRaises(BatchLedgerError):
            import_source(self.catalog, "bad", source)
        self.assertEqual(self.catalog.summary()["datasets"], 0)
        self.assertEqual(self.catalog.summary()["audit_events"], 0)

    def test_snapshot_change_is_rejected(self):
        source = self.root / "source.jsonl"
        source.write_text('{"a":1}\n', encoding="utf-8")
        previous = inspect_source(source)
        source.write_text('{"a":2}\n', encoding="utf-8")
        with patch("batchledger.services.intake.inspect_source", return_value=previous):
            with self.assertRaises(IntegrityError):
                import_source(self.catalog, "data", source)
        self.assertEqual(self.catalog.summary()["datasets"], 0)

    def test_zip_import_uses_original_archive_format(self):
        source = self.root / "sources.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("b.jsonl", '{"id":2}\n')
            archive.writestr("a.jsonl", '{"id":1}\n')
        item = import_source(self.catalog, "archive", source)
        self.assertEqual(list(self.catalog.records(item.id)), [{"id": 1}, {"id": 2}])
        self.assertEqual(item.metadata["source"]["format"], "zip")

    def test_archive_traversal_never_publishes(self):
        source = self.root / "bad.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("../escape.jsonl", "{}\n")
        with self.assertRaises(BatchLedgerError):
            import_source(self.catalog, "archive", source)
        self.assertEqual(self.catalog.summary()["datasets"], 0)
        self.assertFalse((self.root / "escape.jsonl").exists())

    def test_explicit_format_and_row_budget(self):
        source = self.root / "source.data"
        source.write_text('{"a":1}\n{"a":2}\n', encoding="utf-8")
        with self.assertRaises(BatchLedgerError):
            import_source(
                self.catalog, "data", source, ReadOptions(format="jsonl", max_rows=1)
            )
        self.assertEqual(self.catalog.summary()["datasets"], 0)
        item = import_source(self.catalog, "data", source, ReadOptions(format="jsonl"))
        self.assertEqual(item.row_count, 2)
