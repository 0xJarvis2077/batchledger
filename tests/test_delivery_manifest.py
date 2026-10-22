"""Manifest claims have strict schema and agree with snapshot identity."""

import copy
import hashlib
import unittest

from batchledger.delivery.manifest import make_manifest, validate_manifest
from batchledger.delivery.options import BundleLimits
from batchledger.delivery.provenance import make_provenance, verify_provenance
from batchledger.errors import IntegrityError
from batchledger.storage.datasets import dataset_identity


def example_manifest():
    content_hash = hashlib.sha256(b"{}").hexdigest()
    dataset = {
        "name": "synthetic",
        "created_at": "2026-01-01T00:00:00Z",
        "row_count": 1,
        "content_hash": content_hash,
        "metadata": {"source": "synthetic"},
        "parent_id": None,
    }
    dataset["id"] = dataset_identity(
        dataset["name"], content_hash, dataset["metadata"], None
    )
    return make_manifest(
        dataset,
        {
            "records.jsonl": {"sha256": content_hash, "bytes": 2},
            "provenance.json": {"sha256": "a" * 64, "bytes": 20},
        },
        {"csv": False, "csv_columns": None, "formula_escape": True},
        BundleLimits(),
    )


class ManifestTests(unittest.TestCase):
    def test_manifest_roundtrip_is_detached(self):
        value = example_manifest()
        checked = validate_manifest(value)
        checked["dataset"]["metadata"]["source"] = "changed"
        self.assertEqual(value["dataset"]["metadata"]["source"], "synthetic")

    def test_unknown_keys_and_versions_fail(self):
        for change in (
            {"unknown": 1},
            {"version": True},
            {"version": 2},
            {"format": "zip"},
        ):
            with self.assertRaises(IntegrityError):
                validate_manifest({**example_manifest(), **change})

    def test_dataset_identity_is_recomputed(self):
        value = example_manifest()
        for field, changed in (
            ("name", "other"),
            ("metadata", {}),
            ("parent_id", "b" * 64),
            ("content_hash", "b" * 64),
            ("id", "b" * 64),
        ):
            invalid = copy.deepcopy(value)
            invalid["dataset"][field] = changed
            with self.subTest(field=field), self.assertRaises(IntegrityError):
                validate_manifest(invalid)

    def test_bad_counts_timestamp_and_types_fail(self):
        for field, changed in (
            ("row_count", True),
            ("row_count", -1),
            ("created_at", "2026-01-01"),
            ("created_at", "invalid"),
            ("metadata", []),
            ("parent_id", 1),
        ):
            value = example_manifest()
            value["dataset"][field] = changed
            with self.subTest(field=field), self.assertRaises(IntegrityError):
                validate_manifest(value)

    def test_files_match_export_options_exactly(self):
        value = example_manifest()
        value["files"]["surprise.txt"] = {"sha256": "a" * 64, "bytes": 1}
        with self.assertRaises(IntegrityError):
            validate_manifest(value)
        value = example_manifest()
        value["export"]["csv"] = True
        value["export"]["csv_columns"] = ["id"]
        with self.assertRaises(IntegrityError):
            validate_manifest(value)

    def test_member_bytes_and_checksums_are_checked(self):
        for changes in (
            {"bytes": -1},
            {"bytes": True},
            {"sha256": "bad"},
            {"extra": 1},
        ):
            value = example_manifest()
            value["files"]["records.jsonl"].update(changes)
            with self.assertRaises(IntegrityError):
                validate_manifest(value)

    def test_record_hash_must_equal_dataset_content_hash(self):
        value = example_manifest()
        value["files"]["records.jsonl"]["sha256"] = "b" * 64
        with self.assertRaisesRegex(IntegrityError, "disagree"):
            validate_manifest(value)

    def test_total_and_header_limits(self):
        for limits in (
            BundleLimits(max_total_bytes=10),
            BundleLimits(max_member_bytes=10),
            BundleLimits(max_manifest_bytes=10),
        ):
            with self.assertRaises(IntegrityError):
                validate_manifest(example_manifest(), limits)

    def test_invalid_export_flags_and_columns(self):
        for options in (
            {"csv": 1, "csv_columns": None, "formula_escape": True},
            {"csv": False, "csv_columns": [], "formula_escape": True},
            {"csv": True, "csv_columns": ["a", "a"], "formula_escape": True},
            {"csv": True, "csv_columns": [""], "formula_escape": True},
        ):
            value = example_manifest()
            value["export"] = options
            with self.assertRaises(IntegrityError):
                validate_manifest(value)

    def test_provenance_must_match_all_semantic_claims(self):
        dataset = example_manifest()["dataset"]
        provenance = make_provenance(dataset)
        verify_provenance(provenance, dataset)
        for key in provenance:
            modified = copy.deepcopy(provenance)
            modified[key] = "changed"
            with self.subTest(key=key), self.assertRaises(IntegrityError):
                verify_provenance(modified, dataset)
