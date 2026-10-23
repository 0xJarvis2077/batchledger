"""Prove a backup can restore and verify without altering the backup or live work."""

from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main
from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.pipeline import JobQueue
from batchledger.services.backup import verify_backup
from batchledger.storage import Catalog, Workspace
from batchledger.storage.backup import backup_catalog, check_snapshot, restore_workspace


class BackupVerificationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "live"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.source = self.catalog.put("input", [{"id": "a"}, {"id": "b"}])
        self.catalog.aliases.set("current", self.source.id)
        self.snapshot = self.root / "backup.sqlite3"
        self.manifest = backup_catalog(self.catalog.database, self.snapshot)

    def modify_backup(self, statement):
        with closing(sqlite3.connect(self.snapshot)) as connection:
            connection.execute(statement)
            connection.commit()

    def invoke(self, *options):
        output, errors = io.StringIO(), io.StringIO()
        absent = self.root / "unused-workspace"
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(
                [
                    "--workspace",
                    str(absent),
                    "verify-backup",
                    str(self.snapshot),
                    *options,
                ]
            )
        self.assertFalse(absent.exists())
        return status, output.getvalue(), errors.getvalue()

    def test_valid_backup_verifies_records_audit_and_checksum_without_changes(self):
        original = self.snapshot.read_bytes()
        before = list(self.catalog.database.connection.iterdump())
        result = verify_backup(self.snapshot, expected_sha256=self.manifest["sha256"])
        self.assertTrue(result["verified"])
        self.assertEqual(result["datasets"], 1)
        self.assertEqual(result["records"], 2)
        self.assertEqual(result["audit"]["events"], 2)
        self.assertEqual(result["sha256"], self.manifest["sha256"])
        self.assertEqual(result["bytes"], len(original))
        self.assertEqual(self.snapshot.read_bytes(), original)
        self.assertEqual(list(self.catalog.database.connection.iterdump()), before)
        self.assertFalse(self.snapshot.with_name(self.snapshot.name + "-wal").exists())

    def test_valid_sqlite_with_tampered_data_fails_deep_verification(self):
        self.modify_backup("UPDATE records SET payload='{}' WHERE ordinal=0")
        check_snapshot(self.snapshot)
        original = self.snapshot.read_bytes()
        with self.assertRaises(IntegrityError):
            verify_backup(self.snapshot)
        self.assertEqual(self.snapshot.read_bytes(), original)

    def test_audit_tampering_is_detected_even_when_sqlite_pages_are_valid(self):
        self.modify_backup("UPDATE audit SET previous_hash='broken' WHERE sequence=1")
        check_snapshot(self.snapshot)
        with self.assertRaises(IntegrityError):
            verify_backup(self.snapshot)

    def test_invalid_json_in_catalog_is_an_integrity_error(self):
        self.modify_backup("UPDATE records SET payload='[' WHERE ordinal=0")
        status, output, errors = self.invoke()
        self.assertEqual((status, output), (5, ""))
        self.assertEqual(json.loads(errors)["error"], "integrity_error")

    def test_checksum_mismatch_does_not_start_restore(self):
        with patch(
            "batchledger.services.backup.restore_workspace",
            side_effect=AssertionError("must reject before restore"),
        ):
            with self.assertRaises(IntegrityError):
                verify_backup(self.snapshot, expected_sha256="0" * 64)

    def test_invalid_checksum_is_rejected_before_source_io(self):
        absent = self.root / "missing"
        for value in ("", "A" * 64, "g" * 64, "a" * 63, False, 1):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                verify_backup(absent, expected_sha256=value)

    def test_swapped_valid_backup_after_admission_is_rejected(self):
        alternate = self.root / "alternate.sqlite3"
        self.catalog.put("later", [{"id": "c"}])
        backup_catalog(self.catalog.database, alternate)

        def swap(snapshot, destination, **kwargs):
            snapshot.write_bytes(alternate.read_bytes())
            return restore_workspace(snapshot, destination, **kwargs)

        with patch("batchledger.services.backup.restore_workspace", side_effect=swap):
            with self.assertRaises(IntegrityError):
                verify_backup(self.snapshot)

    def test_disposable_workspace_is_cleaned_after_success_and_failure(self):
        original_temporary_directory = tempfile.TemporaryDirectory
        for corrupt in (False, True):
            with self.subTest(corrupt=corrupt):
                if corrupt:
                    self.modify_backup("UPDATE audit SET hash='bad'")
                before = set(self.root.iterdir())
                with patch(
                    "batchledger.services.backup.tempfile.TemporaryDirectory",
                    side_effect=lambda **kwargs: original_temporary_directory(
                        dir=self.root, **kwargs
                    ),
                ):
                    if corrupt:
                        with self.assertRaises(IntegrityError):
                            verify_backup(self.snapshot)
                    else:
                        verify_backup(self.snapshot)
                self.assertEqual(set(self.root.iterdir()), before)

    def test_existing_running_jobs_are_not_recovered_or_claimed(self):
        queue = JobQueue(self.catalog.database)
        job = queue.enqueue(
            {"version": 1, "steps": [{"id": "work", "kind": "noop"}]}, "running", now=0
        )
        queue.claim("abandoned", now=0, lease_seconds=1)
        saved = self.root / "with-queue.sqlite3"
        backup_catalog(self.catalog.database, saved)
        original = saved.read_bytes()
        self.assertTrue(verify_backup(saved)["verified"])
        self.assertEqual(saved.read_bytes(), original)
        self.assertEqual(queue.get(job.id).state, "running")

    def test_cli_needs_no_workspace_and_emits_stable_json(self):
        status, output, errors = self.invoke("--sha256", self.manifest["sha256"])
        self.assertEqual((status, errors), (0, ""))
        self.assertTrue(json.loads(output)["verified"])
        status, output, errors = self.invoke("--sha256", "bad")
        self.assertEqual((status, output), (2, ""))
        self.assertEqual(json.loads(errors)["error"], "validation_error")

    def test_non_snapshot_inputs_keep_existing_error_contracts(self):
        with self.assertRaises(NotFoundError):
            verify_backup(self.root / "absent")
        link = self.root / "link.sqlite3"
        link.symlink_to(self.snapshot)
        with self.assertRaises(NotFoundError):
            verify_backup(link)
        self.snapshot.write_bytes(b"not sqlite")
        with self.assertRaises(IntegrityError):
            verify_backup(self.snapshot)
