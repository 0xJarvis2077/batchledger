"""Pin independently verified bundles to separately recorded archive identities."""

from contextlib import contextmanager
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.delivery import BundleLimits, export_dataset, verify_bundle
from batchledger.delivery.streams import stable_snapshot
from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage import Catalog, Workspace


class ExpectedChecksumTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "bundle.zip"
        self.other = self.root / "other.zip"
        Workspace.initialize(self.root / "workspace")
        with Catalog(self.root / "workspace") as catalog:
            first = catalog.put("first", [{"id": 1}, {"id": 2}])
            second = catalog.put("second", [{"id": 3}])
            self.original = export_dataset(catalog, first.id, self.path)
            self.replacement = export_dataset(catalog, second.id, self.other)

    def test_matching_exported_checksum_preserves_existing_report_contract(self):
        # Keep the existing positional limits argument and report shape intact.
        self.assertEqual(
            verify_bundle(self.path, BundleLimits()),
            verify_bundle(
                self.path, BundleLimits(), expected_sha256=self.original["sha256"]
            ),
        )

    def test_different_internally_valid_bundle_does_not_match_recorded_checksum(self):
        self.assertTrue(verify_bundle(self.other)["verified"])
        with self.assertRaisesRegex(IntegrityError, "SHA-256.*expected"):
            verify_bundle(self.other, expected_sha256=self.original["sha256"])

    def test_malformed_checksum_is_rejected_before_missing_file_admission(self):
        for checksum in (
            "",
            "0" * 63,
            "0" * 65,
            "g" * 64,
            "A" * 64,
            "0" * 64 + "\n",
            " " + "0" * 64,
            "０" * 64,
            1,
            True,
            b"0" * 64,
        ):
            with (
                self.subTest(checksum=checksum),
                self.assertRaisesRegex(ValidationError, "expected_sha256"),
            ):
                verify_bundle(self.root / "missing.zip", expected_sha256=checksum)

    def test_matching_checksum_does_not_skip_zip_validation_or_resource_limits(self):
        invalid = self.root / "not-a-zip"
        invalid.write_bytes(b"not a ZIP archive")
        with self.assertRaises(IntegrityError):
            verify_bundle(
                invalid,
                expected_sha256=hashlib.sha256(invalid.read_bytes()).hexdigest(),
            )
        with self.assertRaises(IntegrityError):
            verify_bundle(
                self.path,
                BundleLimits(max_rows=1),
                expected_sha256=self.original["sha256"],
            )

    def test_checksum_and_semantics_use_the_same_snapshot_if_path_is_replaced(self):
        original = self.path.read_bytes()
        replacement = self.other.read_bytes()

        @contextmanager
        def replace_after_snapshot(path, maximum):
            with stable_snapshot(path, maximum) as state:
                path.write_bytes(replacement)
                yield state

        with patch(
            "batchledger.delivery.verify.stable_snapshot", replace_after_snapshot
        ):
            result = verify_bundle(self.path, expected_sha256=self.original["sha256"])
            self.assertEqual(result["sha256"], self.original["sha256"])
            self.assertEqual(result["rows"], 2)
            self.path.write_bytes(original)
            with self.assertRaisesRegex(IntegrityError, "expected checksum"):
                verify_bundle(self.path, expected_sha256=self.replacement["sha256"])
