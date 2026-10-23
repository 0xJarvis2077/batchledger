"""Pin intake to expected bytes before any catalog publication."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main
from batchledger.errors import IntegrityError, ValidationError
from batchledger.ingest import ReadOptions, inspect_source, read_records
from batchledger.services.intake import import_source
from batchledger.storage import Catalog, Workspace


class PinnedIntakeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "work"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.path = self.root / "input.jsonl"
        self.original = b'{"id":1}\n'
        self.path.write_bytes(self.original)
        self.checksum = hashlib.sha256(self.original).hexdigest()

    def assert_unpublished(self):
        self.assertEqual(self.catalog.summary()["datasets"], 0)
        self.assertEqual(self.catalog.summary()["audit_events"], 0)

    def command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(["--workspace", str(self.workspace), *map(str, args)])
        return status, out.getvalue(), err.getvalue()

    def test_match_keeps_positional_options_and_content_identity(self):
        original = import_source(self.catalog, "raw", self.path, ReadOptions())
        pinned = import_source(
            self.catalog,
            "raw",
            self.path,
            ReadOptions(),
            expected_sha256=self.checksum,
        )
        self.assertEqual(pinned, original)
        self.assertEqual(self.catalog.summary()["datasets"], 1)
        self.assertEqual(pinned.metadata["source"]["sha256"], self.checksum)
        self.assertEqual(list(self.catalog.records(pinned.id)), [{"id": 1}])

    def test_mismatch_never_calls_catalog_publication(self):
        with patch.object(self.catalog, "put", wraps=self.catalog.put) as put:
            with self.assertRaisesRegex(IntegrityError, "SHA-256.*expected"):
                import_source(self.catalog, "raw", self.path, expected_sha256="0" * 64)
            put.assert_not_called()
        self.assert_unpublished()

    def test_invalid_checksum_is_rejected_before_any_source_io(self):
        for checksum in (
            "",
            "a" * 63,
            "a" * 65,
            "G" * 64,
            "A" * 64,
            "a" * 64 + "\n",
            " " + "a" * 64,
            "ａ" * 64,
            1,
            True,
            b"a" * 64,
        ):
            with (
                self.subTest(checksum=checksum),
                patch("batchledger.services.intake.inspect_source") as inspect,
                self.assertRaisesRegex(ValidationError, "expected_sha256"),
            ):
                import_source(
                    self.catalog,
                    "raw",
                    self.root / "missing.jsonl",
                    expected_sha256=checksum,
                )
            inspect.assert_not_called()
        self.assert_unpublished()

    def test_pin_does_not_bypass_parsing_or_size_limits(self):
        self.path.write_bytes(b'{"id":1}\ninvalid\n')
        checksum = hashlib.sha256(self.path.read_bytes()).hexdigest()
        with self.assertRaises(ValidationError):
            import_source(self.catalog, "raw", self.path, expected_sha256=checksum)
        self.assert_unpublished()
        self.path.write_bytes(self.original)
        with self.assertRaises(ValidationError):
            import_source(
                self.catalog,
                "raw",
                self.path,
                ReadOptions(max_file_bytes=1),
                expected_sha256=self.checksum,
            )
        self.assert_unpublished()

    def test_source_replaced_before_copy_cannot_publish_expected_metadata(self):
        previous = inspect_source(self.path)
        self.path.write_bytes(b'{"id":2}\n')
        with patch("batchledger.services.intake.inspect_source", return_value=previous):
            with self.assertRaises(IntegrityError):
                import_source(
                    self.catalog, "raw", self.path, expected_sha256=self.checksum
                )
        self.assert_unpublished()

    def test_source_replaced_after_copy_uses_pinned_private_records(self):
        def replace_source_before_parsing(snapshot, options):
            self.path.write_bytes(b'{"id":2}\n')
            return read_records(snapshot, options)

        with patch(
            "batchledger.services.intake.read_records", replace_source_before_parsing
        ):
            pinned = import_source(
                self.catalog, "raw", self.path, expected_sha256=self.checksum
            )
        self.assertEqual(list(self.catalog.records(pinned.id)), [{"id": 1}])
        self.assertEqual(pinned.metadata["source"]["sha256"], self.checksum)
        self.assertNotEqual(
            hashlib.sha256(self.path.read_bytes()).hexdigest(), self.checksum
        )

    def test_cli_matching_checksum_has_json_success(self):
        status, out, err = self.command(
            "ingest", "raw", self.path, "--sha256", self.checksum
        )
        self.assertEqual(status, 0)
        self.assertEqual(err, "")
        self.assertEqual(json.loads(out)["metadata"]["source"]["sha256"], self.checksum)
        self.assertEqual(self.catalog.summary()["datasets"], 1)

    def test_cli_checksum_mismatch_is_integrity_error_without_partial_publish(self):
        status, out, err = self.command(
            "ingest", "raw", self.path, "--sha256", "0" * 64
        )
        self.assertEqual(status, 5)
        self.assertEqual(out, "")
        self.assertEqual(json.loads(err)["error"], "integrity_error")
        self.assert_unpublished()

    def test_cli_invalid_checksum_is_validation_error_before_missing_source(self):
        status, out, err = self.command(
            "ingest", "raw", self.root / "absent.jsonl", "--sha256", "bad"
        )
        self.assertEqual(status, 2)
        self.assertEqual(out, "")
        self.assertEqual(json.loads(err)["error"], "validation_error")
        self.assertIn("expected_sha256", json.loads(err)["message"])
        self.assert_unpublished()
