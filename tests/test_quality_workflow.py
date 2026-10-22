"""Full quality stories exercise parsing, indexes, gates and quarantine together."""

import copy
import unittest

from batchledger.errors import ValidationError
from batchledger.quality import QualitySpec, validate_iter, validate_records


class QualityWorkflowTests(unittest.TestCase):
    def test_synthetic_batch_has_explainable_quarantine(self):
        rows = [
            {"id": "A01", "start": 1, "end": 3, "status": "ready"},
            {"id": "A01", "start": 2, "end": 4, "status": "ready"},
            {"id": "B02", "start": 5, "end": 2, "status": "unknown"},
            {"id": "bad", "start": 0, "end": 1, "status": "ready"},
        ]
        original = copy.deepcopy(rows)
        spec = QualitySpec.from_dict(
            {
                "allowed_fields": ["id", "start", "end", "status"],
                "min_rows": 1,
                "rules": [
                    {
                        "id": "id-shape",
                        "kind": "regex",
                        "field": "id",
                        "pattern": "[A-Z]\\d{2}",
                    },
                    {"id": "unique-id", "kind": "unique", "fields": ["id"]},
                    {
                        "id": "ordered",
                        "kind": "compare",
                        "field": "start",
                        "other": "end",
                        "operator": "le",
                    },
                    {
                        "id": "state",
                        "kind": "enum",
                        "field": "status",
                        "values": ["ready", "held"],
                    },
                ],
            }
        )
        result = validate_records(rows, spec)
        self.assertEqual(result.accepted, [rows[0]])
        self.assertEqual(result.rejected, rows[1:])
        self.assertEqual(result.report["counts"]["row_errors"], 4)
        self.assertEqual(result.report["rule_counts"]["unique-id"], 1)
        self.assertEqual(rows, original)
        self.assertFalse(result.report["passed"])

    def test_stream_and_materialized_results_agree(self):
        spec = QualitySpec.from_dict(
            {
                "rules": [
                    {"id": "number", "kind": "type", "field": "v", "type": "integer"},
                ]
            }
        )
        rows = [{"v": 1}, {"v": "1"}, {"v": True}, {"v": 2}]
        result = validate_records(rows, spec)
        with validate_iter(iter(rows), spec) as stream:
            decisions = list(stream)
            self.assertEqual(
                result.accepted, [d.record for d in decisions if d.accepted]
            )
            self.assertEqual(
                result.rejected, [d.record for d in decisions if not d.accepted]
            )
            self.assertEqual(result.report, stream.report)

    def test_large_stream_uses_disk_index_and_bounded_diagnostics(self):
        spec = QualitySpec.from_dict(
            {
                "max_records": 5001,
                "max_issues": 3,
                "rules": [
                    {"id": "u", "kind": "unique", "fields": ["id"]},
                ],
            }
        )
        with validate_iter(({"id": i % 100} for i in range(5000)), spec) as stream:
            accepted = sum(decision.accepted for decision in stream)
            self.assertEqual(accepted, 100)
            self.assertEqual(stream.report["counts"]["row_errors"], 4900)
            self.assertEqual(len(stream.report["issues"]), 3)

    def test_index_limit_aborts_whole_materialization(self):
        spec = QualitySpec.from_dict(
            {
                "max_unique_values": 1,
                "rules": [
                    {"id": "u", "kind": "unique", "fields": ["id"]},
                ],
            }
        )
        with self.assertRaisesRegex(ValidationError, "unique-value"):
            validate_records([{"id": 1}, {"id": 2}], spec)

    def test_input_failure_does_not_return_partial_materialized_result(self):
        def broken():
            yield {"id": 1}
            raise OSError("truncated source")

        with self.assertRaisesRegex(OSError, "truncated"):
            validate_records(broken(), QualitySpec.from_dict({}))

    def test_sequential_runs_have_no_shared_unique_state(self):
        spec = QualitySpec.from_dict(
            {
                "rules": [
                    {"id": "u", "kind": "unique", "fields": ["id"]},
                ]
            }
        )
        for _ in range(3):
            self.assertEqual(validate_records([{"id": 1}], spec).rejected, [])

    def test_literal_dotted_field_does_not_traverse_nested_objects(self):
        spec = QualitySpec.from_dict(
            {
                "rules": [
                    {"id": "literal", "kind": "required", "field": "a.b"},
                ]
            }
        )
        result = validate_records([{"a.b": 1}, {"a": {"b": 1}}], spec)
        self.assertEqual(result.accepted, [{"a.b": 1}])
        self.assertEqual(result.rejected, [{"a": {"b": 1}}])

    def test_result_and_report_mutation_cannot_change_source_or_later_runs(self):
        rows = [{"values": [1]}]
        spec = QualitySpec.from_dict({})
        first = validate_records(rows, spec)
        first.accepted[0]["values"].append(2)
        first.report["counts"]["rows"] = 999
        second = validate_records(rows, spec)
        self.assertEqual(second.accepted, [{"values": [1]}])
        self.assertEqual(second.report["counts"]["rows"], 1)
