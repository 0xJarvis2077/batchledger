"""Sorting is stable; duplicate retention has explicit identity semantics."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, iter_transformed, transform_records


class OrderingTests(unittest.TestCase):
    def execute(self, rows, operation):
        return transform_records(
            rows, TransformPlan.from_dict({"operations": [operation]})
        )

    def test_stable_multi_key_sort(self):
        rows = [
            {"g": "b", "x": 1, "id": 1},
            {"g": "a", "x": 1, "id": 2},
            {"g": "a", "x": 2, "id": 3},
            {"g": "a", "x": 2, "id": 4},
        ]
        result = self.execute(
            rows,
            {"op": "sort", "by": [{"field": "g"}, {"field": "x", "descending": True}]},
        )
        self.assertEqual([row["id"] for row in result.records], [3, 4, 2, 1])
        self.assertEqual([row["id"] for row in rows], [1, 2, 3, 4])

    def test_null_placement_independent_of_direction(self):
        rows = [{"x": 1}, {"x": None}, {"x": 2}]
        for descending in (True, False):
            for nulls in ("first", "last"):
                with self.subTest(descending=descending, nulls=nulls):
                    result = self.execute(
                        rows,
                        {
                            "op": "sort",
                            "by": [
                                {"field": "x", "descending": descending, "nulls": nulls}
                            ],
                        },
                    )
                    values = [row["x"] for row in result.records]
                    numbers = [2, 1] if descending else [1, 2]
                    self.assertEqual(
                        values,
                        [None] + numbers if nulls == "first" else numbers + [None],
                    )

    def test_mixed_scalars_have_total_order(self):
        rows = [{"x": "a"}, {"x": 2}, {"x": False}, {"x": -1}]
        result = self.execute(rows, {"op": "sort", "by": [{"field": "x"}]})
        self.assertEqual([row["x"] for row in result.records], [False, -1, 2, "a"])

    def test_complex_or_missing_sort_value_fails_even_single_row(self):
        for rows in ([{"x": []}], [{}]):
            with self.subTest(rows=rows), self.assertRaises(ValidationError):
                self.execute(rows, {"op": "sort", "by": [{"field": "x"}]})

    def test_dedupe_first_and_last_merge_provenance(self):
        rows = [
            {"id": 1, "x": "first"},
            {"id": 2, "x": "other"},
            {"id": 1, "x": "last"},
        ]
        for keep in ("first", "last"):
            result = self.execute(rows, {"op": "dedupe", "keys": ["id"], "keep": keep})
            self.assertEqual(result.records[0]["x"], keep)
            self.assertEqual(result.lineage["rows"][0]["source_rows"], [1, 3])
            self.assertEqual([row["id"] for row in result.records], [1, 2])

    def test_duplicate_error_policy(self):
        with self.assertRaisesRegex(ValidationError, "Duplicate"):
            self.execute(
                [{"id": 1}, {"id": 1}],
                {"op": "dedupe", "keys": ["id"], "keep": "error"},
            )

    def test_composite_keys_and_json_types(self):
        rows = [
            {"a": True, "b": 1},
            {"a": 1, "b": 1},
            {"a": 1, "b": 2},
            {"a": 1, "b": 1},
        ]
        result = self.execute(rows, {"op": "dedupe", "keys": ["a", "b"]})
        self.assertEqual(len(result.records), 3)

    def test_global_operations_reject_streaming_before_consumption(self):
        observed = []

        def records():
            observed.append(True)
            yield {"x": 1}

        plan = TransformPlan.from_dict(
            {"operations": [{"op": "sort", "by": [{"field": "x"}]}]}
        )
        with self.assertRaisesRegex(ValidationError, "Global"):
            list(iter_transformed(records(), plan))
        self.assertEqual(observed, [])

    def test_sort_options_are_strict(self):
        cases = [
            {"op": "sort", "by": []},
            {"op": "sort", "by": ["x"]},
            {"op": "sort", "by": [{"field": "x", "descending": 1}]},
            {"op": "sort", "by": [{"field": "x"}, {"field": "x"}]},
            {"op": "dedupe", "keys": ["x"], "keep": "any"},
        ]
        for operation in cases:
            with self.subTest(operation=operation), self.assertRaises(ValidationError):
                self.execute([], operation)
