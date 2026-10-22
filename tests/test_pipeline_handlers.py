"""Only trusted registered callables execute and they cannot mutate checkpoint inputs."""

import unittest

from batchledger.errors import ValidationError
from batchledger.pipeline import HandlerRegistry, PipelinePlan


class HandlerTests(unittest.TestCase):
    def step(self, kind="work", config=None):
        return PipelinePlan.from_dict(
            {"version": 1, "steps": [{"id": "a", "kind": kind, "config": config or {}}]}
        ).steps[0]

    def test_registry_is_explicit_and_frozen(self):
        mapping = {"work": lambda config, inputs: {"ok": True}}
        registry = HandlerRegistry(mapping)
        mapping.clear()
        self.assertEqual(registry.kinds, ("work",))
        self.assertEqual(registry.invoke(self.step(), {}), {"ok": True})

    def test_invalid_registry_shapes_and_noncallables_fail(self):
        for mapping in (
            {},
            [],
            {"work": "module.function"},
            {"bad kind": lambda a, b: {}},
        ):
            with self.subTest(mapping=mapping), self.assertRaises(ValidationError):
                HandlerRegistry(mapping)

    def test_unknown_kind_is_rejected_before_invocation(self):
        registry = HandlerRegistry({"work": lambda config, inputs: {}})
        plan = PipelinePlan.from_dict(
            {"version": 1, "steps": [{"id": "a", "kind": "unknown"}]}
        )
        with self.assertRaises(ValidationError):
            registry.validate(plan)
        with self.assertRaises(ValidationError):
            registry.invoke(self.step("unknown"), {})

    def test_handler_arguments_are_detached_from_stored_objects(self):
        def mutate(config, inputs):
            config["nested"].append(2)
            inputs["parent"]["nested"].append(3)
            return {"ok": True}

        step = self.step(config={"nested": [1]})
        inputs = {"parent": {"nested": [1]}}
        HandlerRegistry({"work": mutate}).invoke(step, inputs)
        self.assertEqual(step.config, {"nested": [1]})
        self.assertEqual(inputs, {"parent": {"nested": [1]}})

    def test_handler_result_is_a_detached_finite_object(self):
        source = {"nested": [1]}
        result = HandlerRegistry({"work": lambda config, inputs: source}).invoke(
            self.step(), {}
        )
        source["nested"].append(2)
        self.assertEqual(result, {"nested": [1]})
        for value in (None, [], {"n": float("nan")}, {"x": object()}):
            registry = HandlerRegistry({"work": lambda config, inputs: value})
            with self.assertRaises(ValidationError):
                registry.invoke(self.step(), {})
