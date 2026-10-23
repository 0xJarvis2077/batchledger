"""Replay complete quality publications, rejecting valid hashes of wrong decisions."""

from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main
from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.quality import QualitySpec
from batchledger.services.quality import run_quality
from batchledger.services.quality_replay import replay_quality
from batchledger.storage import Catalog, Workspace


class QualityReplayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "workspace"
        Workspace.initialize(self.root)
        self.catalog = Catalog(self.root)
        self.addCleanup(self.catalog.close)
        self.source = self.catalog.put("source", [{"id": 1}, {"id": 1}, {"id": 2}])
        self.spec = QualitySpec.from_dict(
            {"rules": [{"id": "unique-id", "kind": "unique", "fields": ["id"]}]}
        )
        self.result = run_quality(self.catalog, self.source.id, "gate", self.spec)
        self.publication = self.catalog.resolve(self.result["receipt_id"])

    def snapshot(self):
        return list(self.catalog.database.connection.iterdump())

    def receipt(self, **changes):
        with closing(self.catalog.records(self.publication.id)) as records:
            value = next(records)
        value.update(changes)
        return self.catalog.put(
            "alternate.receipt", [value], self.publication.metadata, self.source.id
        )

    def replacement(self, role, records, **metadata):
        original = self.catalog.resolve(self.result[role])
        return self.catalog.put(
            "alternate." + role,
            records,
            {**original.metadata, **metadata},
            original.parent_id,
        )

    def test_failed_gate_replays_via_alias_without_writes(self):
        self.catalog.aliases.set("reviewed", self.publication.id)
        before = self.snapshot()
        result = replay_quality(self.catalog, "reviewed")
        self.assertTrue(result["replayed"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["counts"], self.result["counts"])
        self.assertEqual(result["source_id"], self.source.id)
        self.assertEqual(result["receipt_id"], self.publication.id)
        self.assertEqual(self.snapshot(), before)

    def test_error_budget_keeps_quarantine_and_warning_rule_keeps_accepted_rows(self):
        definition = self.spec.to_dict()
        for warning in (False, True):
            with self.subTest(warning=warning):
                definition["rules"][0]["severity"] = "warning" if warning else "error"
                definition["max_errors"] = 0 if warning else 1
                original = run_quality(
                    self.catalog,
                    self.source.id,
                    "permissive",
                    QualitySpec.from_dict(definition),
                )
                result = replay_quality(self.catalog, original["receipt_id"])
                self.assertTrue(result["passed"])
                self.assertEqual(result["counts"]["accepted"], 3 if warning else 2)
                self.assertEqual(result["counts"]["rejected"], 0 if warning else 1)

    def test_empty_dataset_and_dataset_gate_are_reproducible(self):
        empty = self.catalog.put("empty", [])
        for minimum in (0, 1):
            with self.subTest(minimum=minimum):
                original = run_quality(
                    self.catalog,
                    empty.id,
                    "empty-gate",
                    QualitySpec.from_dict({"min_rows": minimum}),
                )
                result = replay_quality(self.catalog, original["receipt_id"])
                self.assertEqual(result["passed"], minimum == 0)
                self.assertEqual(result["counts"]["rows"], 0)

    def test_truncated_issue_samples_and_statistics_replay_exactly(self):
        spec = QualitySpec.from_dict(
            {**self.spec.to_dict(), "max_issues": 0, "max_field_stats": 0}
        )
        original = run_quality(self.catalog, self.source.id, "bounded", spec)
        result = replay_quality(self.catalog, original["receipt_id"])
        self.assertEqual(result["counts"]["sampled_issues"], 0)
        self.assertGreater(result["counts"]["omitted_issues"], 0)

    def test_every_linked_snapshot_is_hash_verified(self):
        ids = [self.source.id] + [
            self.result[key]
            for key in (
                "spec_id",
                "dataset_id",
                "rejected_id",
                "report_id",
                "receipt_id",
            )
        ]
        connection = self.catalog.database.connection
        for identifier in ids:
            with self.subTest(identifier=identifier):
                payload = connection.execute(
                    "SELECT payload FROM records WHERE dataset_id=? AND ordinal=0",
                    (identifier,),
                ).fetchone()[0]
                connection.execute(
                    "UPDATE records SET payload='{}' WHERE dataset_id=? AND ordinal=0",
                    (identifier,),
                )
                with self.assertRaises(IntegrityError):
                    replay_quality(self.catalog, self.publication.id)
                connection.execute(
                    "UPDATE records SET payload=? WHERE dataset_id=? AND ordinal=0",
                    (payload, identifier),
                )

    def test_valid_hashes_do_not_hide_wrong_partition_contents_or_order(self):
        cases = [
            ("dataset_id", []),
            ("dataset_id", [{"id": 2}, {"id": 1}]),
            ("dataset_id", [{"id": True}, {"id": 2}]),
            ("dataset_id", [{"id": 1}, {"id": 2}, {"id": 3}]),
            ("rejected_id", []),
            ("rejected_id", [{"id": 9}]),
            ("rejected_id", [{"id": 1}, {"id": 1}]),
        ]
        for role, records in cases:
            with self.subTest(role=role, records=records):
                alternate = self.replacement(role, records)
                publication = self.receipt(**{role: alternate.id})
                before = self.snapshot()
                with self.assertRaises(IntegrityError):
                    replay_quality(self.catalog, publication.id)
                self.assertEqual(self.snapshot(), before)

    def test_report_requires_correct_content_order_and_section_count(self):
        original = list(self.catalog.records(self.result["report_id"]))
        changed = [dict(item) for item in original]
        changed[0] = {"section": "version", "value": 9}
        for records in (
            changed,
            original[:-1],
            original + [original[0]],
            list(reversed(original)),
        ):
            with self.subTest(length=len(records)):
                alternate = self.replacement("report_id", records)
                publication = self.receipt(report_id=alternate.id)
                with self.assertRaises(IntegrityError):
                    replay_quality(self.catalog, publication.id)

    def test_receipt_decision_and_exact_value_types_are_checked(self):
        for changes in (
            {"passed": True},
            {"passed": 0},
            {"counts": {}},
            {"unexpected": "field"},
        ):
            with self.subTest(changes=changes):
                publication = self.receipt(**changes)
                with self.assertRaises(IntegrityError):
                    replay_quality(self.catalog, publication.id)

    def test_missing_and_malformed_evidence_references_are_integrity_errors(self):
        for identifier in ("0" * 64, "bad", None, False):
            with self.subTest(identifier=identifier):
                publication = self.receipt(report_id=identifier)
                with self.assertRaises(IntegrityError):
                    replay_quality(self.catalog, publication.id)

    def test_receipt_cannot_swap_specification_reference(self):
        publication = self.receipt(spec_id=self.source.id)
        with self.assertRaises(IntegrityError):
            replay_quality(self.catalog, publication.id)

    def test_partition_requires_consistent_provenance(self):
        alternate = self.replacement(
            "dataset_id", [{"id": 1}, {"id": 2}], source_id="0" * 64
        )
        publication = self.receipt(dataset_id=alternate.id)
        with self.assertRaises(IntegrityError):
            replay_quality(self.catalog, publication.id)

    def test_receipt_requires_one_record_and_correct_parent(self):
        value = list(self.catalog.records(self.publication.id))[0]
        for records, parent in (
            ([], self.source.id),
            ([value, value], self.source.id),
            ([value], None),
        ):
            with self.subTest(count=len(records), parent=parent):
                alternate = self.catalog.put(
                    "bad-receipt", records, self.publication.metadata, parent
                )
                with self.assertRaises(IntegrityError):
                    replay_quality(self.catalog, alternate.id)

    def test_non_receipt_and_missing_root_have_actionable_errors(self):
        for identifier in (
            self.source.id,
            self.result["report_id"],
            self.result["dataset_id"],
        ):
            with (
                self.subTest(identifier=identifier),
                self.assertRaises(ValidationError),
            ):
                replay_quality(self.catalog, identifier)
        with self.assertRaises(NotFoundError):
            replay_quality(self.catalog, "0" * 64)

    def test_specification_must_be_valid_consistent_and_fit_its_source(self):
        for definition, metadata, fingerprint in (
            (self.spec.to_dict(), {"kind": "other"}, self.spec.fingerprint),
            (self.spec.to_dict(), {"kind": "quality_spec"}, "0" * 64),
            ({"unknown": True}, {"kind": "quality_spec"}, "0" * 64),
            ({"max_records": 1}, {"kind": "quality_spec"}, None),
            ({"max_record_bytes": 1}, {"kind": "quality_spec"}, None),
        ):
            with self.subTest(
                definition=definition, metadata=metadata, fingerprint=fingerprint
            ):
                specification = self.catalog.put(
                    "alternate.spec", [definition], metadata
                )
                shared = {
                    "source_id": self.source.id,
                    "spec_id": specification.id,
                    "spec_digest": fingerprint
                    or QualitySpec.from_dict(definition).fingerprint,
                }
                value = list(self.catalog.records(self.publication.id))[0]
                value["spec_id"] = specification.id
                for role in ("dataset_id", "rejected_id", "report_id"):
                    original = self.catalog.resolve(self.result[role])
                    replacement = self.catalog.put(
                        "rebound." + role,
                        self.catalog.records(original.id),
                        {**shared, "kind": original.metadata["kind"]},
                        self.source.id,
                    )
                    value[role] = replacement.id
                publication = self.catalog.put(
                    "rebound.receipt",
                    [value],
                    {**shared, "kind": "quality_receipt"},
                    self.source.id,
                )
                with self.assertRaises(IntegrityError):
                    replay_quality(self.catalog, publication.id)

    def test_partition_mismatch_closes_all_open_record_streams(self):
        alternate = self.replacement("dataset_id", [{"id": 99}])
        publication = self.receipt(dataset_id=alternate.id)
        original = self.catalog.records
        active = set()

        def tracked(reference, *args, **kwargs):
            token = object()
            active.add(token)
            try:
                yield from original(reference, *args, **kwargs)
            finally:
                active.remove(token)

        with patch.object(self.catalog, "records", side_effect=tracked):
            with self.assertRaises(IntegrityError):
                replay_quality(self.catalog, publication.id)
        self.assertEqual(active, set())

    def test_cli_failed_gate_replay_exits_zero_and_corruption_exits_five(self):
        def invoke(identifier):
            output, errors = io.StringIO(), io.StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                status = main(
                    ["--workspace", str(self.root), "replay-quality", identifier]
                )
            return status, output.getvalue(), errors.getvalue()

        status, output, errors = invoke(self.publication.id)
        self.assertEqual((status, errors), (0, ""))
        self.assertFalse(json.loads(output)["passed"])
        self.assertTrue(json.loads(output)["replayed"])
        bad = self.receipt(passed=True)
        status, output, errors = invoke(bad.id)
        self.assertEqual((status, output), (5, ""))
        self.assertEqual(json.loads(errors)["error"], "integrity_error")
