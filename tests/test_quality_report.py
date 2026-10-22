"""Report aggregation stays exact when its diagnostic samples are capped."""

import hashlib
import unittest

from batchledger.quality import QualitySpec, summarize_report, validate_records


class ReportTests(unittest.TestCase):
    def test_empty_report_has_defined_content_identity(self):
        result = validate_records([], QualitySpec.from_dict({}))
        self.assertEqual(
            result.report["content_digest"], hashlib.sha256(b"").hexdigest()
        )
        self.assertEqual(result.report["counts"]["rows"], 0)
        self.assertTrue(result.report["passed"])

    def test_issue_sampling_does_not_change_exact_totals(self):
        spec = QualitySpec.from_dict(
            {
                "max_issues": 2,
                "rules": [
                    {"id": "required", "kind": "required", "field": "id"},
                ],
            }
        )
        report = validate_records([{}, {}, {}, {}], spec).report
        self.assertEqual(report["counts"]["row_errors"], 4)
        self.assertEqual(report["counts"]["dataset_errors"], 1)
        self.assertEqual(report["counts"]["issues"], 5)
        self.assertEqual(report["counts"]["sampled_issues"], 2)
        self.assertEqual(report["counts"]["omitted_issues"], 3)
        self.assertEqual([item["row"] for item in report["issues"]], [1, 2])
        self.assertEqual(report["rule_counts"]["required"], 4)
        self.assertEqual(report["dataset_issues"][0]["code"], "error_budget")

    def test_zero_issue_sample_still_keeps_dataset_failure_reasons(self):
        spec = QualitySpec.from_dict({"max_issues": 0, "min_rows": 2})
        report = validate_records([], spec).report
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["counts"]["omitted_issues"], 1)
        self.assertEqual(report["dataset_issues"][0]["code"], "min_rows")

    def test_record_identity_is_canonical_but_order_sensitive(self):
        spec = QualitySpec.from_dict({})
        a = validate_records([{"b": 2, "a": 1}, {"a": 2}], spec).report
        b = validate_records([{"a": 1, "b": 2}, {"a": 2}], spec).report
        c = validate_records([{"a": 2}, {"a": 1, "b": 2}], spec).report
        self.assertEqual(a["content_digest"], b["content_digest"])
        self.assertNotEqual(a["content_digest"], c["content_digest"])

    def test_same_input_and_configuration_produce_same_report(self):
        spec = QualitySpec.from_dict(
            {
                "rules": [
                    {"id": "id", "kind": "unique", "fields": ["id"]},
                ]
            }
        )
        rows = [{"id": 1}, {"id": 1}]
        self.assertEqual(
            validate_records(rows, spec).report, validate_records(rows, spec).report
        )

    def test_human_summary_exposes_truncation_and_failure(self):
        spec = QualitySpec.from_dict({"min_rows": 2, "max_field_stats": 0})
        summary = summarize_report(validate_records([{"a": 1}], spec).report)
        self.assertIn("Quality gate: FAIL", summary)
        self.assertIn("min_rows", summary)
        self.assertIn("truncated", summary)
        self.assertTrue(summary.endswith("\n"))

    def test_error_budget_never_releases_invalid_rows(self):
        spec = QualitySpec.from_dict(
            {
                "max_errors": 1,
                "rules": [
                    {"id": "r", "kind": "required", "field": "id"},
                ],
            }
        )
        result = validate_records([{}, {"id": 1}], spec)
        self.assertTrue(result.report["passed"])
        self.assertEqual(result.accepted, [{"id": 1}])
        self.assertEqual(result.rejected, [{}])

    def test_warning_only_report_passes(self):
        spec = QualitySpec.from_dict(
            {
                "rules": [
                    {
                        "id": "w",
                        "kind": "required",
                        "field": "id",
                        "severity": "warning",
                    },
                ]
            }
        )
        result = validate_records([{}], spec)
        self.assertTrue(result.report["passed"])
        self.assertEqual(result.report["counts"]["warnings"], 1)
        self.assertEqual(result.accepted, [{}])
