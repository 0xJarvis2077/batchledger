"""Execution budgets fail deterministically without returning partial results."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, iter_transformed, transform_records


class LimitTests(unittest.TestCase):
    def test_input_row_limit(self):
        plan = TransformPlan.from_dict({"operations": [], "max_rows": 1})
        with self.assertRaisesRegex(ValidationError, "max_rows"):
            transform_records([{}, {}], plan)

    def test_input_byte_limit(self):
        plan = TransformPlan.from_dict({"operations": [], "max_bytes": 2})
        self.assertEqual(transform_records([{}], plan).records, [{}])
        with self.assertRaisesRegex(ValidationError, "max_bytes"):
            transform_records([{}, {}], plan)

    def test_expanding_defaults_obey_output_budget(self):
        plan = TransformPlan.from_dict(
            {
                "operations": [{"op": "defaults", "values": {"x": "a" * 50}}],
                "max_bytes": 20,
            }
        )
        with self.assertRaisesRegex(ValidationError, "Output"):
            transform_records([{}], plan)

    def test_total_output_budget(self):
        plan = TransformPlan.from_dict(
            {
                "operations": [{"op": "defaults", "values": {"x": "a" * 20}}],
                "max_bytes": 40,
            }
        )
        with self.assertRaisesRegex(ValidationError, "Output"):
            transform_records([{}, {}], plan)

    def test_stream_consumes_only_on_demand(self):
        consumed = []

        def source():
            for i in range(5):
                consumed.append(i)
                yield {"id": i}

        stream = iter_transformed(source(), TransformPlan.from_dict({"operations": []}))
        self.assertEqual(consumed, [])
        self.assertEqual(next(stream), {"id": 0})
        self.assertEqual(consumed, [0])

    def test_invalid_record_reports_before_result(self):
        with self.assertRaises(ValidationError):
            transform_records(
                [{"ok": 1}, {"bad": object()}],
                TransformPlan.from_dict({"operations": []}),
            )
