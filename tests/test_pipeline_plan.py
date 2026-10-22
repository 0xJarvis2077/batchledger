"""Pipeline definitions are closed, immutable and topologically valid."""

import unittest

from batchledger.errors import ValidationError
from batchledger.pipeline import PipelinePlan


class PlanTests(unittest.TestCase):
    def plan(self, steps):
        return PipelinePlan.from_dict({"version": 1, "steps": steps})

    def test_minimum_step_defaults(self):
        plan = self.plan([{"id": "read", "kind": "ingest"}])
        self.assertEqual(plan.steps[0].config, {})
        self.assertEqual(plan.steps[0].depends_on, ())

    def test_dependency_order_does_not_require_declared_sort(self):
        plan = self.plan(
            [
                {"id": "end", "kind": "save", "depends_on": ["read"]},
                {"id": "read", "kind": "ingest"},
            ]
        )
        self.assertEqual([step.id for step in plan.ordered_steps()], ["read", "end"])

    def test_independent_steps_preserve_declaration_order(self):
        plan = self.plan([{"id": name, "kind": "compute"} for name in ("z", "a", "m")])
        self.assertEqual([step.id for step in plan.ordered_steps()], ["z", "a", "m"])

    def test_diamond_dependencies_are_supported(self):
        plan = self.plan(
            [
                {"id": "a", "kind": "compute"},
                {"id": "b", "kind": "compute", "depends_on": ["a"]},
                {"id": "c", "kind": "compute", "depends_on": ["a"]},
                {"id": "d", "kind": "compute", "depends_on": ["b", "c"]},
            ]
        )
        self.assertEqual([step.id for step in plan.ordered_steps()], list("abcd"))

    def test_unknown_fields_and_missing_fields_are_rejected(self):
        for value in (
            {"steps": []},
            {"version": 1},
            {"version": 2, "steps": []},
            {"version": True, "steps": []},
            {"version": 1, "steps": [], "x": 1},
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                PipelinePlan.from_dict(value)
        with self.assertRaises(ValidationError):
            self.plan([{"id": "a", "kind": "x", "shell": "command"}])

    def test_duplicate_unknown_self_and_cyclic_dependencies_fail(self):
        cases = [
            [{"id": "a", "kind": "x"}, {"id": "a", "kind": "x"}],
            [{"id": "a", "kind": "x", "depends_on": ["missing"]}],
            [{"id": "a", "kind": "x", "depends_on": ["a"]}],
            [
                {"id": "a", "kind": "x", "depends_on": ["b"]},
                {"id": "b", "kind": "x", "depends_on": ["a"]},
            ],
        ]
        for steps in cases:
            with self.subTest(steps=steps), self.assertRaises(ValidationError):
                self.plan(steps)

    def test_identifiers_and_dependency_shapes_are_validated(self):
        for step in (
            {"id": "../x", "kind": "x"},
            {"id": "a", "kind": ""},
            {"id": "a", "kind": "x", "depends_on": "b"},
            {"id": "a", "kind": "x", "depends_on": [1]},
            {"id": "a", "kind": "x", "depends_on": ["b", "b"]},
        ):
            with self.subTest(step=step), self.assertRaises(ValidationError):
                self.plan([step])

    def test_config_is_a_frozen_snapshot(self):
        source = {"nested": [1]}
        plan = self.plan([{"id": "a", "kind": "x", "config": source}])
        original = plan.identity
        source["nested"].append(2)
        plan.steps[0].config["nested"].append(3)
        plan.to_dict()["steps"].clear()
        self.assertEqual(plan.steps[0].config, {"nested": [1]})
        self.assertEqual(plan.identity, original)

    def test_equivalent_config_order_has_identical_identity(self):
        left = self.plan([{"id": "a", "kind": "x", "config": {"x": 1, "y": 2}}])
        right = self.plan([{"id": "a", "kind": "x", "config": {"y": 2, "x": 1}}])
        self.assertEqual(left.identity, right.identity)

    def test_plan_roundtrip_and_step_lookup(self):
        plan = self.plan([{"id": "a", "kind": "x"}])
        self.assertEqual(PipelinePlan.from_dict(plan.to_dict()), plan)
        self.assertEqual(plan.step("a"), plan.steps[0])
        with self.assertRaises(ValidationError):
            plan.step("missing")

    def test_empty_and_oversized_plans_fail(self):
        for steps in ([], [{"id": f"s{index}", "kind": "x"} for index in range(129)]):
            with self.assertRaises(ValidationError):
                self.plan(steps)

    def test_configs_reject_nonfinite_nonstring_keys_and_big_payloads(self):
        for config in ([], {"x": float("nan")}, {1: "x"}, {"x": "a" * 70_000}):
            with self.subTest(kind=type(config)), self.assertRaises(ValidationError):
                self.plan([{"id": "a", "kind": "x", "config": config}])
