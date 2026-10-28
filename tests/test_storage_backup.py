from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from batchledger.errors import ConflictError, IntegrityError, NotFoundError
from batchledger.storage.backup import backup_catalog, check_snapshot, restore_workspace
from batchledger.storage.atomic import publish_directory
from batchledger.storage.catalog import Catalog
from batchledger.storage.health import verify_catalog
from batchledger.storage.workspace import Workspace


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        Workspace.initialize(self.root / "live")
        self.catalog = Catalog(self.root / "live")
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.catalog.close)

    def test_backup_includes_committed_wal_and_restores(self):
        item = self.catalog.put("data", [{"id": n} for n in range(50)])
        self.catalog.aliases.set("latest", item.id)
        snapshot = self.root / "backup.sqlite3"
        manifest = backup_catalog(self.catalog.database, snapshot)
        self.assertEqual(manifest["datasets"], 1)
        self.catalog.put("later", [{"id": 999}])
        restored = restore_workspace(
            snapshot, self.root / "restored", expected_sha256=manifest["sha256"]
        )
        with Catalog(restored.root) as catalog:
            self.assertEqual(catalog.summary()["datasets"], 1)
            self.assertEqual(catalog.resolve("latest").id, item.id)
            self.assertEqual(verify_catalog(catalog)["records"], 50)

    def test_backup_does_not_overwrite(self):
        destination = self.root / "backup.sqlite3"
        destination.write_bytes(b"existing")
        with self.assertRaises(ConflictError):
            backup_catalog(self.catalog.database, destination)
        self.assertEqual(destination.read_bytes(), b"existing")

    def test_snapshot_validation(self):
        destination = self.root / "bad.sqlite3"
        with self.assertRaises(NotFoundError):
            check_snapshot(destination)
        destination.write_bytes(b"not a database")
        with self.assertRaises(IntegrityError):
            check_snapshot(destination)
        self.assertEqual(destination.read_bytes(), b"not a database")

    def test_restore_checksum_mismatch_does_not_publish(self):
        snapshot = self.root / "backup.sqlite3"
        backup_catalog(self.catalog.database, snapshot)
        destination = self.root / "restore"
        with self.assertRaises(IntegrityError):
            restore_workspace(snapshot, destination, expected_sha256="f" * 64)
        self.assertFalse(destination.exists())

    def test_restore_refuses_existing_workspace(self):
        snapshot = self.root / "backup.sqlite3"
        backup_catalog(self.catalog.database, snapshot)
        with self.assertRaises(ConflictError):
            restore_workspace(snapshot, self.root / "live")
        self.assertTrue((self.root / "live" / "workspace.json").is_file())

    def test_restore_does_not_replace_concurrently_created_empty_directory(self):
        snapshot = self.root / "backup.sqlite3"
        backup_catalog(self.catalog.database, snapshot)
        destination = self.root / "restore"
        original_inode = None

        def competing_publish(source, target):
            nonlocal original_inode
            target.mkdir()
            original_inode = target.stat().st_ino
            publish_directory(source, target)

        with patch("batchledger.storage.backup.publish_directory", competing_publish):
            with self.assertRaises(ConflictError):
                restore_workspace(snapshot, destination)
        self.assertEqual(destination.stat().st_ino, original_inode)
        self.assertEqual(list(destination.iterdir()), [])
        self.assertEqual(list(self.root.glob(".restore-*")), [])

    def test_backup_refuses_active_transaction(self):
        with self.catalog.database.transaction():
            with self.assertRaises(ConflictError):
                backup_catalog(self.catalog.database, self.root / "backup.sqlite3")

    def test_snapshot_rejects_unrelated_sqlite_database(self):
        unrelated = self.root / "unrelated.sqlite3"
        with closing(sqlite3.connect(unrelated)) as connection:
            connection.execute("PRAGMA user_version=1")
            connection.execute("CREATE TABLE other(id)")
        with self.assertRaises(IntegrityError):
            check_snapshot(unrelated)

    def test_snapshot_rejects_future_version(self):
        snapshot = self.root / "backup.sqlite3"
        backup_catalog(self.catalog.database, snapshot)
        with closing(sqlite3.connect(snapshot)) as connection:
            connection.execute("PRAGMA user_version=22")
        with self.assertRaises(IntegrityError):
            check_snapshot(snapshot)
