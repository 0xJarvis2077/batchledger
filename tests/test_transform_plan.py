"""Plans are strict, deterministic values rather than executable scripts."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, transform_records


class PlanTests(unittest.TestCase):
    def test_empty_pipeline_is_explicit_identity(self):
        plan = TransformPlan.from_dict({"operations": []})
        self.assertEqual(transform_records([{"id": 1}], plan).records, [{"id": 1}])

    def test_plan_is_independent_of_mutable_source(self):
        source = {"operations": [{"op": "select", "fields": ["id"]}]}
        plan = TransformPlan.from_dict(source)
        source["operations"][0]["fields"].append("other")
        exported = plan.to_dict()
        exported["operations"].clear()
        self.assertEqual(plan.operations, [{"op": "select", "fields": ["id"]}])

    def test_defaults_normalize_identity(self):
        first = TransformPlan.from_dict({"operations": []})
        second = TransformPlan.from_dict(first.to_dict())
        self.assertEqual(first.fingerprint, second.fingerprint)

    def test_invalid_plans_are_rejected(self):
        cases = [
            None,
            [],
            {},
            {"operations": {}},
            {"operations": [None]},
            {"operations": [], "other": 1},
            {"operations": [], "version": True},
            {"operations": [], "version": 2},
            {"operations": [], "max_rows": 0},
            {"operations": [], "max_rows": True},
            {"operations": [], "max_bytes": -1},
            {"operations": [{"op": "exec", "code": "print(1)"}]},
            {"operations": [{"op": "select", "fields": ["id", "id"]}]},
            {"operations": [{"op": "select", "fields": [""]}]},
            {"operations": [{"op": "select", "fields": ["id"], "missing": "null"}]},
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                TransformPlan.from_dict(value)

    def test_max_operation_count(self):
        with self.assertRaises(ValidationError):
            TransformPlan.from_dict(
                {"operations": [{"op": "select", "fields": []}] * 101}
            )
