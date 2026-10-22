"""Realistic multi-step reconciliation through the public transformation API."""

import copy
import random
import unittest

from batchledger.errors import ValidationError
from batchledger.transform import (
    TransformPlan,
    iter_transformed,
    transform_records,
    verify_result,
)


class WorkflowTests(unittest.TestCase):
    def test_imported_strings_to_verified_aggregate(self):
        source = [
            {"id": "a", "region": " east ", "quantity": "2", "price": "3.5"},
            {"id": "b", "region": "WEST", "quantity": "1", "price": "8.0"},
            {"id": "a", "region": " east ", "quantity": "2", "price": "3.5"},
            {"id": "c", "region": "east", "quantity": "0", "price": "3.5"},
        ]
        original = copy.deepcopy(source)
        plan = TransformPlan.from_dict(
            {
                "operations": [
                    {"op": "text", "field": "region", "mode": "strip"},
                    {"op": "text", "field": "region", "mode": "upper"},
                    {"op": "cast", "field": "quantity", "to": "integer"},
                    {"op": "cast", "field": "price", "to": "number"},
                    {"op": "dedupe", "keys": ["id"]},
                    {
                        "op": "filter",
                        "where": {"gt": [{"field": "quantity"}, {"literal": 0}]},
                    },
                    {
                        "op": "derive",
                        "field": "total",
                        "expression": {
                            "multiply": [{"field": "quantity"}, {"field": "price"}]
                        },
                    },
                    {
                        "op": "group",
                        "by": ["region"],
                        "aggregations": {
                            "amount": {"op": "sum", "field": "total"},
                            "orders": {"op": "count"},
                        },
                    },
                    {
                        "op": "lookup",
                        "left_keys": ["region"],
                        "right_keys": ["code"],
                        "records": [
                            {"code": "EAST", "owner": "Team A"},
                            {"code": "WEST", "owner": "Team B"},
                        ],
                        "select": {"owner": "owner"},
                    },
                    {"op": "sort", "by": [{"field": "amount", "descending": True}]},
                ]
            }
        )
        result = transform_records(source, plan)
        self.assertEqual(
            result.records,
            [
                {"region": "WEST", "amount": 8.0, "orders": 1, "owner": "Team B"},
                {"region": "EAST", "amount": 7.0, "orders": 1, "owner": "Team A"},
            ],
        )
        self.assertEqual(
            result.lineage["rows"],
            [
                {"output_row": 1, "source_rows": [2]},
                {"output_row": 2, "source_rows": [1, 3]},
            ],
        )
        self.assertEqual(source, original)
        verify_result(result, plan)

    def test_row_local_stream_matches_materialized_result(self):
        rng = random.Random(821)
        rows = [{"x": str(rng.randrange(100)), "label": " A "} for _ in range(500)]
        plan = TransformPlan.from_dict(
            {
                "operations": [
                    {"op": "cast", "field": "x", "to": "integer"},
                    {
                        "op": "filter",
                        "where": {"ge": [{"field": "x"}, {"literal": 50}]},
                    },
                    {"op": "text", "field": "label", "mode": "strip"},
                ]
            }
        )
        self.assertEqual(
            list(iter_transformed(iter(rows), plan)),
            transform_records(rows, plan).records,
        )

    def test_every_intermediate_obeys_budget(self):
        plan = TransformPlan.from_dict(
            {
                "max_bytes": 40,
                "operations": [
                    {"op": "defaults", "values": {"large": "x" * 100}},
                    {"op": "drop", "fields": ["large"]},
                ],
            }
        )
        with self.assertRaisesRegex(ValidationError, "Output"):
            transform_records([{}], plan)
        with self.assertRaisesRegex(ValidationError, "Output"):
            list(iter_transformed([{}], plan))

    def test_generator_failure_never_publishes_result(self):
        def source():
            yield {"id": 1}
            raise OSError("synthetic input interruption")

        with self.assertRaisesRegex(OSError, "interruption"):
            transform_records(source(), TransformPlan.from_dict({"operations": []}))

    def test_large_bounded_group_is_deterministic(self):
        rows = [{"bucket": index % 17, "value": index} for index in range(2000)]
        plan = TransformPlan.from_dict(
            {
                "operations": [
                    {
                        "op": "group",
                        "by": ["bucket"],
                        "aggregations": {"sum": {"op": "sum", "field": "value"}},
                    }
                ]
            }
        )
        first = transform_records(iter(rows), plan)
        second = transform_records(iter(rows), plan)
        self.assertEqual(first, second)
        self.assertEqual(sum(row["sum"] for row in first.records), sum(range(2000)))
        self.assertEqual(
            sum(len(row["source_rows"]) for row in first.lineage["rows"]), 2000
        )

    def test_invalid_unicode_and_depth_rejected(self):
        for row in ({"x": "\ud800"}, {"\ud800": 1}):
            with self.subTest(row=repr(row)), self.assertRaises(ValidationError):
                transform_records([row], TransformPlan.from_dict({"operations": []}))
        nested = {}
        for _ in range(70):
            nested = {"child": nested}
        with self.assertRaisesRegex(ValidationError, "nesting"):
            transform_records([nested], TransformPlan.from_dict({"operations": []}))

    def test_plan_size_is_bounded(self):
        with self.assertRaisesRegex(ValidationError, "8 MiB"):
            TransformPlan.from_dict(
                {
                    "operations": [
                        {"op": "defaults", "values": {"x": "a" * (8 * 1024 * 1024)}}
                    ]
                }
            )

    def test_lookup_expansion_is_stopped_by_output_budget(self):
        plan = TransformPlan.from_dict(
            {
                "max_bytes": 100,
                "operations": [
                    {
                        "op": "lookup",
                        "left_keys": ["id"],
                        "right_keys": ["id"],
                        "records": [{"id": 1, "payload": "x" * 60}],
                        "select": {"payload": "payload"},
                    }
                ],
            }
        )
        with self.assertRaisesRegex(ValidationError, "Output exceeds"):
            transform_records([{"id": 1}, {"id": 1}], plan)
