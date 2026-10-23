"""Tune quality rules against immutable data without filling the catalog."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main
from batchledger.errors import IntegrityError, ValidationError
from batchledger.quality import QualitySpec, validate_records
from batchledger.services.quality import (
    preview_quality,
    run_quality,
    load_quality_report,
)
from batchledger.storage import Catalog, Workspace


class QualityPreviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.rows = [{"id": "a", "value": 2}, {"id": "a", "value": 3}]
        self.source = self.catalog.put("input", self.rows)
        self.catalog.aliases.set("current", self.source.id)
        self.definition = {
            "rules": [{"id": "unique-id", "kind": "unique", "fields": ["id"]}]
        }
        self.spec = QualitySpec.from_dict(self.definition)
        self.path = self.root / "rules.json"
        self.path.write_text(json.dumps(self.definition), encoding="utf-8")

    def snapshot(self):
        return list(self.catalog.database.connection.iterdump())

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(self.workspace), *map(str, arguments)])
        return status, output.getvalue(), errors.getvalue()

    def test_preview_matches_full_quality_report_without_publication(self):
        before = self.snapshot()
        result = preview_quality(self.catalog, "current", self.spec)
        self.assertEqual(result.pop("source_id"), self.source.id)
        self.assertEqual(result, validate_records(self.rows, self.spec).report)
        self.assertEqual(self.snapshot(), before)
        published = run_quality(self.catalog, self.source.id, "approved", self.spec)
        self.assertEqual(
            result, load_quality_report(self.catalog, published["report_id"])
        )

    def test_failed_preview_returns_full_json_and_exit_eight_without_writes(self):
        before = self.snapshot()
        status, output, errors = self.invoke("quality-check", "current", self.path)
        self.assertEqual((status, errors), (8, ""))
        report = json.loads(output)
        self.assertFalse(report["passed"])
        self.assertTrue(report["complete"])
        self.assertEqual(report["source_id"], self.source.id)
        self.assertEqual(report["counts"]["rejected"], 1)
        self.assertEqual(self.snapshot(), before)

    def test_tuned_error_budget_passes_without_reclassifying_bad_rows(self):
        self.path.write_text(
            json.dumps({**self.definition, "max_errors": 1}), encoding="utf-8"
        )
        status, output, errors = self.invoke("quality-check", "current", self.path)
        self.assertEqual((status, errors), (0, ""))
        result = json.loads(output)
        self.assertTrue(result["passed"])
        self.assertEqual(result["counts"]["rejected"], 1)

    def test_preview_does_not_call_materializing_validation_or_catalog_put(self):
        with (
            patch(
                "batchledger.services.quality.validate_records",
                side_effect=AssertionError("materialized"),
            ),
            patch.object(self.catalog, "put", side_effect=AssertionError("published")),
        ):
            self.assertEqual(
                preview_quality(self.catalog, self.source.id, self.spec)["counts"][
                    "rows"
                ],
                2,
            )

    def test_empty_dataset_and_zero_samples_remain_complete(self):
        empty = self.catalog.put("empty", [])
        report = preview_quality(
            self.catalog,
            empty.id,
            QualitySpec.from_dict(
                {"min_rows": 1, "max_issues": 0, "max_field_stats": 0}
            ),
        )
        self.assertFalse(report["passed"])
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["counts"]["rows"], 0)
        self.assertGreater(report["counts"]["omitted_issues"], 0)

    def test_hard_limit_has_no_partial_report_or_publication(self):
        before = self.snapshot()
        self.path.write_text(json.dumps({"max_records": 1}), encoding="utf-8")
        status, output, errors = self.invoke("quality-check", "current", self.path)
        self.assertEqual((status, output), (2, ""))
        self.assertEqual(json.loads(errors)["error"], "validation_error")
        self.assertEqual(self.snapshot(), before)

    def test_tampered_source_is_rejected_before_success_report(self):
        self.catalog.database.connection.execute(
            "UPDATE records SET digest=? WHERE dataset_id=?", ("0" * 64, self.source.id)
        )
        with self.assertRaises(IntegrityError):
            preview_quality(self.catalog, self.source.id, self.spec)
        status, output, errors = self.invoke("quality-check", self.source.id, self.path)
        self.assertEqual((status, output), (5, ""))
        self.assertEqual(json.loads(errors)["error"], "integrity_error")

    def test_invalid_specifications_and_oversized_files_fail_for_both_commands(self):
        before = self.snapshot()
        for raw in (b"{", b"[]", b'{"unknown":true}', b" " * (1048576 + 1)):
            self.path.write_bytes(raw)
            for args in (
                ("quality-check", "current", self.path),
                ("quality", "current", "gate", self.path),
            ):
                with self.subTest(size=len(raw), command=args[0]):
                    status, output, errors = self.invoke(*args)
                    self.assertEqual((status, output), (2, ""))
                    self.assertEqual(json.loads(errors)["error"], "validation_error")
        self.assertEqual(self.snapshot(), before)

    def test_actual_read_size_is_enforced_even_with_stale_file_metadata(self):
        self.path.write_bytes(b" " * (1048576 + 1))
        with patch.object(
            Path, "stat", side_effect=AssertionError("must bound actual read")
        ):
            status, output, errors = self.invoke("quality-check", "current", self.path)
        self.assertEqual((status, output), (2, ""))
        self.assertIn("1 MiB", json.loads(errors)["message"])

    def test_failed_stream_closes_input_without_leaking_partial_result(self):
        original = self.catalog.records
        active = []

        def tracked(*args, **kwargs):
            active.append(True)
            try:
                yield from original(*args, **kwargs)
            finally:
                active.pop()

        with patch.object(self.catalog, "records", side_effect=tracked):
            with self.assertRaises(ValidationError):
                preview_quality(
                    self.catalog,
                    self.source.id,
                    QualitySpec.from_dict({"max_records": 1}),
                )
        self.assertEqual(active, [])
