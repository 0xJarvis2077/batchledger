"""Grouped reductions preserve source rows and document null behavior."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, transform_records


class GroupTests(unittest.TestCase):
    def execute(self, rows, by, aggregations):
        plan = TransformPlan.from_dict(
            {"operations": [{"op": "group", "by": by, "aggregations": aggregations}]}
        )
        return transform_records(rows, plan)

    def test_grouped_numeric_statistics(self):
        rows = [
            {"g": "b", "v": 10},
            {"g": "a", "v": 2},
            {"g": "a", "v": 4},
            {"g": "a", "v": None},
        ]
        aggregations = {
            "count": {"op": "count"},
            **{
                name: {"op": name, "field": "v"}
                for name in ("sum", "mean", "min", "max")
            },
        }
        result = self.execute(rows, ["g"], aggregations)
        self.assertEqual(
            result.records[0],
            {"g": "a", "count": 3, "sum": 6, "mean": 3, "min": 2, "max": 4},
        )
        self.assertEqual(result.lineage["rows"][0]["source_rows"], [2, 3, 4])

    def test_first_last_distinct_ignore_nulls(self):
        rows = [{"v": None}, {"v": "b"}, {"v": "a"}, {"v": "b"}, {"v": None}]
        result = self.execute(
            rows,
            [],
            {
                name: {"op": name, "field": "v"}
                for name in ("first", "last", "count_distinct")
            },
        )
        self.assertEqual(
            result.records, [{"first": "b", "last": "b", "count_distinct": 2}]
        )

    def test_empty_global_group_returns_zero_and_null(self):
        result = self.execute(
            [],
            [],
            {
                "count": {"op": "count"},
                "sum": {"op": "sum", "field": "v"},
                "mean": {"op": "mean", "field": "v"},
            },
        )
        self.assertEqual(result.records, [{"count": 0, "sum": 0, "mean": None}])
        self.assertEqual(result.lineage["rows"][0]["source_rows"], [])

    def test_empty_keyed_group_is_empty(self):
        self.assertEqual(self.execute([], ["g"], {"n": {"op": "count"}}).records, [])

    def test_all_null_min_max(self):
        result = self.execute(
            [{"v": None}],
            [],
            {name: {"op": name, "field": "v"} for name in ("min", "max")},
        )
        self.assertEqual(result.records, [{"min": None, "max": None}])

    def test_bad_types_never_coerce(self):
        for name, values in (
            ("sum", ["1"]),
            ("mean", [True]),
            ("min", [1, "a"]),
            ("max", [{}]),
        ):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                self.execute(
                    [{"v": value} for value in values],
                    [],
                    {"result": {"op": name, "field": "v"}},
                )

    def test_alias_cannot_replace_key(self):
        with self.assertRaisesRegex(ValidationError, "overwrite"):
            self.execute([], ["g"], {"g": {"op": "count"}})

    def test_missing_field_is_not_treated_as_null(self):
        with self.assertRaisesRegex(ValidationError, "Missing"):
            self.execute([{}], [], {"result": {"op": "sum", "field": "v"}})

    def test_empty_and_malformed_aggregates(self):
        for aggregations in (
            {},
            {"x": {"op": "count", "field": "v"}},
            {"x": {"op": "sum"}},
            {"x": {"op": "unknown"}},
        ):
            with (
                self.subTest(aggregations=aggregations),
                self.assertRaises(ValidationError),
            ):
                self.execute([], [], aggregations)
