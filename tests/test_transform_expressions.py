"""Expression syntax has no access to imports, Python eval, attributes or IO."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform.expressions import evaluate, validate


def literal(value):
    return {"literal": value}


class ExpressionTests(unittest.TestCase):
    def check(self, expression, expected, record=None):
        validate(expression)
        self.assertEqual(evaluate(expression, record or {}), expected)

    def test_arithmetic(self):
        for name, expected in [
            ("add", 9),
            ("subtract", 3),
            ("multiply", 18),
            ("divide", 2),
            ("modulo", 0),
        ]:
            self.check({name: [literal(6), literal(3)]}, expected)

    def test_order_comparisons(self):
        for name, expected in [
            ("lt", True),
            ("le", True),
            ("gt", False),
            ("ge", False),
        ]:
            self.check({name: [literal(2), literal(3)]}, expected)
        self.check({"lt": [literal("a"), literal("b")]}, True)

    def test_equality_uses_json_types(self):
        self.check({"eq": [literal(True), literal(1)]}, False)
        self.check({"eq": [literal({"a": 1, "b": 2}), literal({"b": 2, "a": 1})]}, True)
        self.check({"ne": [literal(None), literal(0)]}, True)

    def test_nested_conditional(self):
        expression = {
            "if": [
                {"gt": [{"field": "amount"}, literal(10)]},
                literal("large"),
                literal("small"),
            ]
        }
        self.check(expression, "large", {"amount": 11})
        self.check(expression, "small", {"amount": 10})

    def test_lazy_branches(self):
        invalid = {"divide": [literal(1), literal(0)]}
        self.check({"if": [literal(True), literal("ok"), invalid]}, "ok")
        self.check({"or": [literal(True), invalid]}, True)
        self.check({"and": [literal(False), invalid]}, False)
        self.check({"coalesce": [literal(None), literal("ok"), invalid]}, "ok")

    def test_presence_differs_from_null(self):
        self.check({"exists": "x"}, True, {"x": None})
        self.check({"exists": "x"}, False, {})
        self.check({"is_null": {"field": "x"}}, True, {"x": None})
        self.check({"not": literal(False)}, True)
        self.check({"coalesce": [literal(None), literal(None)]}, None)

    def test_concat_is_explicit(self):
        self.check(
            {"concat": [literal("A"), {"field": "suffix"}]}, "AB", {"suffix": "B"}
        )

    def test_invalid_syntax(self):
        cases = [
            "__import__('os')",
            {},
            {"field": "x", "literal": 1},
            {"eval": "1+1"},
            {"add": [literal(1)]},
            {"and": []},
            {"if": [literal(True), literal(1)]},
            {"literal": object()},
            {"field": ""},
            {"concat": [literal("a")] * 33},
        ]
        for expression in cases:
            with (
                self.subTest(expression=expression),
                self.assertRaises(ValidationError),
            ):
                validate(expression)

    def test_nesting_is_bounded(self):
        expression = literal(1)
        for _ in range(17):
            expression = {"not": expression}
        with self.assertRaisesRegex(ValidationError, "depth"):
            validate(expression)

    def test_type_errors_do_not_coerce(self):
        cases = [
            {"add": [literal(True), literal(1)]},
            {"multiply": [literal("x"), literal(3)]},
            {"concat": [literal("x"), literal(3)]},
            {"and": [literal(1)]},
            {"lt": [literal(None), literal(1)]},
            {"lt": [literal(True), literal(2)]},
            {"divide": [literal(1), literal(0)]},
            {"modulo": [literal(1), literal(0)]},
            {"multiply": [literal(1e308), literal(1e308)]},
        ]
        for expression in cases:
            with (
                self.subTest(expression=expression),
                self.assertRaises(ValidationError),
            ):
                validate(expression)
                evaluate(expression, {})
