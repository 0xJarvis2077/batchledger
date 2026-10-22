"""Streaming decisions preserve source order and fail without partial reports."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ValidationError
from batchledger.quality import QualitySpec, validate_iter


class QualityStreamTests(unittest.TestCase):
    def test_rows_are_isolated_and_source_order_preserved(self):
        records = [{"nested": {"x": [1]}}, {"nested": {"x": [2]}}]
        with validate_iter(records, QualitySpec.from_dict({})) as stream:
            decisions = list(stream)
            self.assertEqual([d.row_number for d in decisions], [1, 2])
            decisions[0].record["nested"]["x"].append(9)
            self.assertEqual(records[0]["nested"]["x"], [1])
            self.assertTrue(stream.report["passed"])

    def test_warning_does_not_quarantine_error_does(self):
        spec = QualitySpec.from_dict(
            {
                "rules": [
                    {"id": "required", "kind": "required", "field": "id"},
                    {
                        "id": "warn",
                        "kind": "required",
                        "field": "label",
                        "severity": "warning",
                    },
                ]
            }
        )
        with validate_iter([{"id": 1}, {}], spec) as stream:
            decisions = list(stream)
            self.assertEqual([d.accepted for d in decisions], [True, False])
            self.assertEqual(stream.report["counts"]["warnings"], 2)
            self.assertEqual(stream.report["counts"]["rejected"], 1)

    def test_allowed_fields_is_one_row_error_regardless_of_extra_count(self):
        spec = QualitySpec.from_dict({"allowed_fields": ["id"]})
        with validate_iter([{"id": 1, "x": 2, "y": 3}], spec) as stream:
            decision = next(stream)
            self.assertEqual(len(decision.issues), 1)
            self.assertFalse(decision.accepted)
            list(stream)
            self.assertEqual(stream.report["code_counts"]["unknown_fields"], 1)

    def test_unique_observes_invalid_first_rows(self):
        spec = QualitySpec.from_dict(
            {
                "rules": [
                    {"id": "req", "kind": "required", "field": "name"},
                    {"id": "u", "kind": "unique", "fields": ["id"]},
                ]
            }
        )
        with validate_iter([{"id": 1}, {"id": 1, "name": "valid"}], spec) as stream:
            decisions = list(stream)
            self.assertFalse(decisions[0].accepted)
            self.assertFalse(decisions[1].accepted)
            self.assertEqual(decisions[1].issues[0].related_row, 1)

    def test_report_requires_exhaustion_even_after_last_yield(self):
        with validate_iter([{}], QualitySpec.from_dict({})) as stream:
            with self.assertRaises(ValidationError):
                _ = stream.report
            next(stream)
            with self.assertRaises(ValidationError):
                _ = stream.report
            self.assertEqual(list(stream), [])
            self.assertEqual(stream.status, "complete")
            self.assertTrue(stream.report["complete"])

    def test_explicit_close_never_marks_partial_report_complete(self):
        stream = validate_iter([{}, {}], QualitySpec.from_dict({}))
        next(stream)
        stream.close()
        self.assertEqual(stream.status, "closed")
        self.assertEqual(list(stream), [])
        with self.assertRaises(ValidationError):
            _ = stream.report

    def test_source_exception_preserved_and_index_cleaned(self):
        def records():
            yield {"id": 1}
            raise OSError("source failed")

        spec = QualitySpec.from_dict(
            {"rules": [{"id": "u", "kind": "unique", "fields": ["id"]}]}
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with validate_iter(records(), spec, temporary_directory=root) as stream:
                next(stream)
                self.assertTrue(list(root.iterdir()))
                with self.assertRaisesRegex(OSError, "source failed"):
                    next(stream)
                self.assertEqual(stream.status, "failed")
                self.assertEqual(list(root.iterdir()), [])
                with self.assertRaises(ValidationError):
                    _ = stream.report

    def test_early_close_releases_upstream_generator(self):
        closed = []

        def records():
            try:
                yield {}
                yield {}
            finally:
                closed.append(True)

        with validate_iter(records(), QualitySpec.from_dict({})) as stream:
            next(stream)
        self.assertEqual(closed, [True])

    def test_hard_record_limit_fails_instead_of_passing_truncated_input(self):
        spec = QualitySpec.from_dict({"max_records": 1})
        with validate_iter([{}, {}], spec) as stream:
            next(stream)
            with self.assertRaisesRegex(ValidationError, "max_records"):
                next(stream)
            with self.assertRaises(ValidationError):
                _ = stream.report

    def test_exact_limit_is_valid(self):
        with validate_iter([{}], QualitySpec.from_dict({"max_records": 1})) as stream:
            list(stream)
            self.assertTrue(stream.report["passed"])

    def test_no_unique_rules_does_not_create_temporary_database(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with validate_iter(
                [{}], QualitySpec.from_dict({}), temporary_directory=root
            ) as stream:
                next(stream)
                self.assertEqual(list(root.iterdir()), [])

    def test_stream_revalidates_directly_constructed_spec(self):
        with self.assertRaises(ValidationError):
            validate_iter([], QualitySpec(rules=(), max_records=-1))
        with self.assertRaises(ValidationError):
            validate_iter([], {})
