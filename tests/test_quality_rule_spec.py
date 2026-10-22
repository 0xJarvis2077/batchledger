"""Every rule option is checked with a closed configuration language."""

import unittest

from batchledger.errors import ValidationError
from batchledger.quality import QualitySpec


def spec_rule(kind, **options):
    rule = {"id": "r", "kind": kind, "field": "x", **options}
    if kind == "unique":
        rule.pop("field")
    return QualitySpec.from_dict({"rules": [rule]})


class RuleSpecTests(unittest.TestCase):
    def test_all_rule_kinds_parse(self):
        examples = [
            ("required", {}),
            ("type", {"type": "integer"}),
            ("range", {"min": -3, "max": 10}),
            ("length", {"min": 0, "max": 20}),
            ("enum", {"values": ["a", None, 1, True]}),
            ("regex", {"pattern": "[A-Z]{2}[0-9]+"}),
            ("unique", {"fields": ["x", "y"]}),
            ("compare", {"other": "y", "operator": "le"}),
        ]
        for kind, options in examples:
            with self.subTest(kind=kind):
                self.assertEqual(spec_rule(kind, **options).rules[0].kind, kind)

    def test_bad_names_and_kinds_rejected(self):
        for value in (
            None,
            {},
            {"id": "x", "kind": "shell"},
            {"id": "", "kind": "required", "field": "a"},
            {"id": "x", "kind": "required", "field": ""},
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                QualitySpec.from_dict({"rules": [value]})

    def test_extra_options_fail(self):
        with self.assertRaisesRegex(ValidationError, "unknown"):
            spec_rule("required", unexpected=True)

    def test_severity_is_closed(self):
        self.assertEqual(
            spec_rule("required", severity="warning").rules[0].severity, "warning"
        )
        for severity in ("warn", None, 2):
            with self.assertRaises(ValidationError):
                spec_rule("required", severity=severity)

    def test_type_name_and_nullable_checked(self):
        for options in (
            {"type": "int"},
            {"type": ["integer"]},
            {"type": "number", "nullable": 1},
        ):
            with self.assertRaises(ValidationError):
                spec_rule("type", **options)

    def test_numeric_bounds_require_finite_real_numbers(self):
        for options in (
            {},
            {"min": True},
            {"min": float("nan")},
            {"min": "1"},
            {"min": 4, "max": 2},
        ):
            with self.assertRaises(ValidationError):
                spec_rule("range", **options)

    def test_exclusive_bounds_require_associated_value(self):
        for options in (
            {"max": 2, "min_exclusive": True},
            {"min": 2, "max_exclusive": True},
            {"min": 2, "min_exclusive": "yes"},
        ):
            with self.assertRaises(ValidationError):
                spec_rule("range", **options)

    def test_length_bounds_are_nonnegative_integers(self):
        for value in (-1, True, 2.5):
            with self.assertRaises(ValidationError):
                spec_rule("length", min=value)

    def test_enum_values_are_bounded_unique_json(self):
        for values in ([], None, ["a", "a"], [object()], list(range(1001))):
            with self.assertRaises(ValidationError):
                spec_rule("enum", values=values)

    def test_enum_rejects_python_only_containers_and_nested_nonstring_keys(self):
        for values in ([(1, 2)], [{1: "x"}], [{"nested": {False: 3}}]):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                spec_rule("enum", values=values)

    def test_regex_rejects_invalid_and_complex_patterns(self):
        for pattern in ("[", "", "(a+)+", "(?=a)", "a|b", r"a\1"):
            with self.subTest(pattern=pattern), self.assertRaises(ValidationError):
                spec_rule("regex", pattern=pattern)

    def test_unique_requires_unique_field_list(self):
        for fields in ([], "x", ["a", "a"]):
            with self.assertRaises(ValidationError):
                spec_rule("unique", fields=fields)
        with self.assertRaises(ValidationError):
            QualitySpec.from_dict(
                {
                    "rules": [
                        {"id": "u", "kind": "unique", "field": "a", "fields": ["a"]}
                    ]
                }
            )

    def test_compare_operator_and_other_field_are_required(self):
        for options in (
            {},
            {"other": "x", "operator": "exec"},
            {"other": "", "operator": "eq"},
        ):
            with self.assertRaises(ValidationError):
                spec_rule("compare", **options)
