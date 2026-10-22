"""Projection preserves original records and rejects destructive collisions."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, transform_records


def run(rows, *operations):
    return transform_records(
        rows, TransformPlan.from_dict({"operations": list(operations)})
    ).records


class ProjectionTests(unittest.TestCase):
    def test_select_uses_literal_names(self):
        self.assertEqual(
            run([{"a.b": 1, "a": {"b": 2}}], {"op": "select", "fields": ["a.b"]}),
            [{"a.b": 1}],
        )

    def test_missing_select_error(self):
        with self.assertRaisesRegex(ValidationError, "Row 1: Missing field: absent"):
            run([{"id": 1}], {"op": "select", "fields": ["absent"]})

    def test_missing_select_ignore(self):
        self.assertEqual(
            run(
                [{"id": 1}],
                {"op": "select", "fields": ["id", "absent"], "missing": "ignore"},
            ),
            [{"id": 1}],
        )

    def test_drop_strict_and_ignore(self):
        self.assertEqual(
            run([{"a": 1, "b": 2}], {"op": "drop", "fields": ["b"]}), [{"a": 1}]
        )
        with self.assertRaises(ValidationError):
            run([{"a": 1}], {"op": "drop", "fields": ["b"]})
        self.assertEqual(
            run([{"a": 1}], {"op": "drop", "fields": ["b"], "missing": "ignore"}),
            [{"a": 1}],
        )

    def test_rename_is_simultaneous(self):
        self.assertEqual(
            run([{"a": 1, "b": 2}], {"op": "rename", "mapping": {"a": "b", "b": "a"}}),
            [{"a": 2, "b": 1}],
        )

    def test_rename_collision_is_never_overwritten(self):
        with self.assertRaisesRegex(ValidationError, "overwrite"):
            run([{"a": 1, "b": 2}], {"op": "rename", "mapping": {"a": "b"}})

    def test_rename_duplicate_destinations_invalid(self):
        with self.assertRaises(ValidationError):
            TransformPlan.from_dict(
                {"operations": [{"op": "rename", "mapping": {"a": "c", "b": "c"}}]}
            )

    def test_rename_missing_strict_and_ignore(self):
        with self.assertRaises(ValidationError):
            run([{}], {"op": "rename", "mapping": {"a": "b"}})
        self.assertEqual(
            run([{}], {"op": "rename", "mapping": {"a": "b"}, "missing": "ignore"}),
            [{}],
        )

    def test_defaults_distinguish_null_and_missing(self):
        operation = {"op": "defaults", "values": {"a": 10, "b": 20}}
        self.assertEqual(run([{"a": None}], operation), [{"a": None, "b": 20}])
        self.assertEqual(
            run([{"a": None}], dict(operation, on_null=True)), [{"a": 10, "b": 20}]
        )

    def test_nested_defaults_do_not_alias_each_other(self):
        original = [{}, {}]
        result = run(original, {"op": "defaults", "values": {"nested": []}})
        result[0]["nested"].append(1)
        self.assertEqual(result[1]["nested"], [])
        self.assertEqual(original, [{}, {}])

    def test_input_is_deep_copied(self):
        original = [{"nested": {"items": [1]}}]
        result = run(original)
        result[0]["nested"]["items"].append(2)
        self.assertEqual(original, [{"nested": {"items": [1]}}])

    def test_python_only_values_rejected(self):
        for row in (
            {1: "number key"},
            {"tuple": (1, 2)},
            {"set": {1}},
            {"x": float("nan")},
            [1],
        ):
            with self.subTest(row=row), self.assertRaises(ValidationError):
                run([row])
