from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from batchledger.codec import parse_json
from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.storage.backup import check_snapshot, restore_workspace
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import object_value
from batchledger.storage.workspace import Workspace


class StorageRegressionTests(unittest.TestCase):
    def test_missing_database_never_becomes_empty_success(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root)
            database = root / "catalog.sqlite3"
            database.unlink()
            with self.assertRaises(NotFoundError):
                Catalog(root)
            with self.assertRaises(NotFoundError):
                Workspace.initialize(root)
            self.assertFalse(database.exists())

    def test_live_wal_cannot_be_restored_by_copying_main_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root / "live")
            with Catalog(root / "live") as catalog:
                catalog.put("live", [{"n": 1}])
                self.assertTrue(Path(str(catalog.database.path) + "-wal").exists())
                with self.assertRaises(IntegrityError):
                    restore_workspace(catalog.database.path, root / "restored")
            self.assertFalse((root / "restored").exists())

    def test_same_table_names_do_not_make_a_valid_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fake.sqlite3"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("PRAGMA user_version=1")
                for table in ("datasets", "records", "aliases", "audit"):
                    connection.execute(f"CREATE TABLE {table}(x TEXT)")
            with self.assertRaises(IntegrityError):
                check_snapshot(path)

    def test_alias_response_is_its_own_committed_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root)
            with Catalog(root) as first, Catalog(root) as second:
                older = first.put("data", [{"n": 1}])
                newer = first.put("data", [{"n": 2}])
                original_get = first.aliases.get

                def concurrent_get(label):
                    second.aliases.set(label, newer.id, expected_revision=1)
                    return original_get(label)

                with patch.object(first.aliases, "get", side_effect=concurrent_get):
                    response = first.aliases.set("latest", older.id)
                self.assertEqual(response.revision, 1)
                self.assertEqual(response.dataset_id, older.id)

    def test_finite_json_contract_covers_exponent_overflow(self):
        for value in ("1e999", "-1e999", '{"nested":[1e999]}'):
            with self.assertRaises(ValidationError):
                parse_json(value)

    def test_cycles_and_non_json_tuples_fail_before_storage_walk(self):
        cycle = {}
        cycle["self"] = cycle
        with self.assertRaises(ValidationError):
            object_value(cycle)
        with self.assertRaises(ValidationError):
            object_value({"tuple": (1, 2)})

    def test_hash_shaped_alias_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root)
            with Catalog(root) as catalog:
                item = catalog.put("data", [])
                with self.assertRaises(ValidationError):
                    catalog.aliases.set("a" * 64, item.id)
                self.assertEqual(catalog.aliases.list(), [])

    def test_corrupt_database_is_a_domain_integrity_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root)
            (root / "catalog.sqlite3").write_bytes(b"damaged synthetic catalog")
            with self.assertRaises(IntegrityError):
                Catalog(root)
