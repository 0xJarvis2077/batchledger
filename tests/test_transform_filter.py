"""Derived fields and filters are composable and preserve source isolation."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, transform_records


class FilterTests(unittest.TestCase):
    def test_derive_then_filter(self):
        plan = TransformPlan.from_dict(
            {
                "operations": [
                    {
                        "op": "derive",
                        "field": "total",
                        "expression": {
                            "multiply": [{"field": "quantity"}, {"field": "price"}]
                        },
                    },
                    {
                        "op": "filter",
                        "where": {"ge": [{"field": "total"}, {"literal": 10}]},
                    },
                ]
            }
        )
        source = [{"quantity": 2, "price": 6}, {"quantity": 1, "price": 3}]
        result = transform_records(source, plan)
        self.assertEqual(result.records, [{"quantity": 2, "price": 6, "total": 12}])
        self.assertNotIn("total", source[0])

    def test_filter_rejects_truthiness(self):
        plan = TransformPlan.from_dict(
            {"operations": [{"op": "filter", "where": {"field": "x"}}]}
        )
        with self.assertRaisesRegex(ValidationError, "boolean"):
            transform_records([{"x": 1}], plan)

    def test_filter_stops_remaining_operations_for_removed_row(self):
        plan = TransformPlan.from_dict(
            {
                "operations": [
                    {"op": "filter", "where": {"exists": "x"}},
                    {"op": "cast", "field": "x", "to": "integer"},
                ]
            }
        )
        self.assertEqual(transform_records([{}, {"x": "1"}], plan).records, [{"x": 1}])

    def test_derive_collision_requires_explicit_overwrite(self):
        operation = {"op": "derive", "field": "x", "expression": {"literal": 2}}
        with self.assertRaisesRegex(ValidationError, "overwrite"):
            transform_records(
                [{"x": 1}], TransformPlan.from_dict({"operations": [operation]})
            )
        operation["overwrite"] = True
        self.assertEqual(
            transform_records(
                [{"x": 1}], TransformPlan.from_dict({"operations": [operation]})
            ).records,
            [{"x": 2}],
        )

    def test_literal_nested_values_do_not_alias(self):
        operation = {
            "op": "derive",
            "field": "x",
            "expression": {"literal": {"items": []}},
        }
        plan = TransformPlan.from_dict({"operations": [operation]})
        result = transform_records([{}, {}], plan).records
        result[0]["x"]["items"].append(1)
        self.assertEqual(result[1]["x"], {"items": []})
        self.assertEqual(plan.operations[0]["expression"], {"literal": {"items": []}})

    def test_invalid_derive_configuration(self):
        cases = [
            {
                "op": "derive",
                "field": "x",
                "expression": {"literal": 1},
                "overwrite": 1,
            },
            {"op": "filter", "where": {"literal": True}, "unknown": True},
        ]
        for operation in cases:
            with self.subTest(operation=operation), self.assertRaises(ValidationError):
                TransformPlan.from_dict({"operations": [operation]})
