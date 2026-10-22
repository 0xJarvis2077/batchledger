"""Text operations are literal, Unicode aware and structurally validated."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, transform_records


class TextTests(unittest.TestCase):
    def execute(self, value, mode="strip", **options):
        operation = dict(op="text", field="name", mode=mode, **options)
        return transform_records(
            [{"name": value}], TransformPlan.from_dict({"operations": [operation]})
        ).records[0]

    def test_unicode_and_whitespace(self):
        self.assertEqual(self.execute("  A\t")["name"], "A")
        self.assertEqual(self.execute("Straße", "casefold")["name"], "strasse")
        self.assertEqual(self.execute("aBc", "upper")["name"], "ABC")
        self.assertEqual(self.execute("aBc", "lower")["name"], "abc")

    def test_explicit_strip_characters(self):
        self.assertEqual(self.execute("--data--", chars="-")["name"], "data")

    def test_replace_is_literal_and_counted(self):
        self.assertEqual(
            self.execute("a.b.c", "replace", old=".", new="-")["name"], "a-b-c"
        )
        self.assertEqual(
            self.execute("a.b.c", "replace", old=".", new="-", count=1)["name"], "a-b.c"
        )
        self.assertEqual(
            self.execute("a.b", "replace", old=".", new="-", count=0)["name"], "a.b"
        )

    def test_target_preserves_source(self):
        self.assertEqual(
            self.execute(" A ", target="clean"), {"name": " A ", "clean": "A"}
        )

    def test_null_is_preserved_by_default(self):
        self.assertIsNone(self.execute(None)["name"])
        with self.assertRaises(ValidationError):
            self.execute(None, allow_null=False)

    def test_non_text_never_stringified_implicitly(self):
        for value in (1, True, [], {}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.execute(value)

    def test_invalid_mode_specific_options(self):
        cases = [
            ("lower", {"chars": "a"}),
            ("strip", {"chars": ""}),
            ("replace", {"old": "", "new": "x"}),
            ("replace", {"old": "a", "new": 1}),
            ("replace", {"old": "a", "new": "x", "count": -2}),
            ("replace", {"old": "a", "new": "x", "count": True}),
            ("strip", {"allow_null": "yes"}),
            ("lower", {"overwrite": 1}),
        ]
        for mode, options in cases:
            with (
                self.subTest(mode=mode, options=options),
                self.assertRaises(ValidationError),
            ):
                self.execute("a", mode, **options)

    def test_cleanup_then_cast_is_explicit_pipeline(self):
        plan = TransformPlan.from_dict(
            {
                "operations": [
                    {"op": "text", "field": "amount", "mode": "strip"},
                    {"op": "cast", "field": "amount", "to": "integer"},
                ]
            }
        )
        self.assertEqual(
            transform_records([{"amount": " 12 "}], plan).records, [{"amount": 12}]
        )
