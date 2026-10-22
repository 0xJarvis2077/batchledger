"""Preallocation budgets and complete JSON/receipt validation regressions."""

import random
import unittest

from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.transform import (
    TransformPlan,
    iter_transformed,
    transform_records,
    verify_result,
)
from batchledger.transform.text_budget import replace_bounded, string_bytes
from batchledger.transform.textops import apply
from batchledger.transform.expressions import evaluate


class AllocationObservedString(str):
    """Observe the actual allocation boundary without constructing a large value."""

    replacements = 0

    def replace(self, old, new, count=-1):
        self.replacements += 1
        return super().replace(old, new, count)


class ReplacementBudgetTests(unittest.TestCase):
    def test_string_size_matches_canonical_encoder(self):
        for text in ("", '"\\', "é中😀", "\u2028", "".join(map(chr, range(32)))):
            with self.subTest(text=text):
                self.assertEqual(string_bytes(text), len(canonical_json(text).encode()))
        with self.assertRaises(ValidationError):
            string_bytes("\ud800")

    def test_rejected_expansion_never_calls_replace(self):
        value = AllocationObservedString("xxxx")
        with self.assertRaisesRegex(ValidationError, "max_bytes"):
            replace_bounded(value, "x", "y" * 32, -1, 16)
        self.assertEqual(value.replacements, 0)

    def test_record_reservation_includes_target_and_other_fields(self):
        for target in ("v", "copy", "existing"):
            with self.subTest(target=target):
                value = AllocationObservedString("xx")
                record = {"v": value, "existing": [1, 2], "extra": "é"}
                operation = {
                    "op": "text",
                    "field": "v",
                    "mode": "replace",
                    "old": "x",
                    "new": "😀\n",
                    "target": target,
                    "overwrite": True,
                }
                expected = dict(record, **{target: "😀\n😀\n"})
                exact = len(canonical_json(expected).encode())
                with self.assertRaisesRegex(ValidationError, "max_bytes"):
                    apply(record, operation, exact - 1)
                self.assertEqual(value.replacements, 0)
                self.assertEqual(apply(record, operation, exact), expected)
                self.assertEqual(value.replacements, 1)

    def test_counts_unicode_escapes_and_nonoverlapping_matches(self):
        randomizer = random.Random(51)
        alphabet = ["a", "b", "é", "😀", "\n", '"', "\\", "\x00"]
        for _ in range(100):
            value = "".join(randomizer.choices(alphabet, k=12))
            old = randomizer.choice(alphabet)
            new = "".join(randomizer.choices(alphabet, k=3))
            count = randomizer.choice([-1, 0, 1, 2, 10**100])
            expected = value.replace(
                old, new, min(value.count(old), count) if count >= 0 else -1
            )
            exact = len(canonical_json(expected).encode())
            self.assertEqual(replace_bounded(value, old, new, count, exact), expected)
            with self.assertRaises(ValidationError):
                replace_bounded(value, old, new, count, exact - 1)
        self.assertEqual(replace_bounded("aaaaa", "aa", "b", -1, 5), "bba")
        self.assertEqual(replace_bounded("a", "a", "b", -1, None), "b")

    def test_engine_passes_remaining_batch_budget_before_second_expansion(self):
        plan = TransformPlan.from_dict(
            {
                "max_bytes": 23,
                "operations": [
                    {
                        "op": "text",
                        "field": "v",
                        "mode": "replace",
                        "old": "x",
                        "new": "yy",
                    }
                ],
            }
        )
        with self.assertRaisesRegex(ValidationError, "Row 2: Replacement"):
            transform_records([{"v": "xx"}, {"v": "xx"}], plan)

    def test_streaming_engine_also_preflights_replacement(self):
        plan = TransformPlan.from_dict(
            {
                "max_bytes": 16,
                "operations": [
                    {
                        "op": "text",
                        "field": "v",
                        "mode": "replace",
                        "old": "x",
                        "new": "y" * 32,
                    }
                ],
            }
        )
        with self.assertRaisesRegex(ValidationError, "Row 1: Replacement"):
            list(iter_transformed([{"v": "xxxx"}], plan))

    def test_concat_checks_nested_expansion_before_join(self):
        expansion = {"concat": [{"field": "v"}] * 16}
        nested = {"eq": [expansion, {"literal": "expected"}]}
        with self.assertRaisesRegex(ValidationError, "concat output"):
            evaluate(nested, {"v": "ab"}, max_bytes=16)
        self.assertEqual(evaluate(expansion, {"v": "ab"}, max_bytes=34), "ab" * 16)
        self.assertFalse(
            evaluate({"and": [{"literal": False}, nested]}, {"v": "ab"}, max_bytes=16)
        )
        for operation in (
            {"op": "derive", "field": "result", "expression": expansion},
            {"op": "filter", "where": nested},
        ):
            plan = TransformPlan.from_dict({"max_bytes": 16, "operations": [operation]})
            with self.assertRaisesRegex(ValidationError, "concat output"):
                transform_records([{"v": "ab"}], plan)
            with self.assertRaisesRegex(ValidationError, "concat output"):
                list(iter_transformed([{"v": "ab"}], plan))

    def test_expression_temporary_budget_does_not_shrink_with_previous_rows(self):
        plan = TransformPlan.from_dict(
            {
                "max_bytes": 20,
                "operations": [
                    {
                        "op": "filter",
                        "where": {
                            "eq": [
                                {"concat": [{"literal": "z" * 15}]},
                                {"literal": "z" * 15},
                            ]
                        },
                    }
                ],
            }
        )
        rows = [{"x": "a"}, {"x": "b"}]
        self.assertEqual(transform_records(rows, plan).records, rows)
        self.assertEqual(list(iter_transformed(rows, plan)), rows)


class ParsedJsonBoundaryTests(unittest.TestCase):
    def execute(self, text, on_error="error", drop=False, stream=False):
        operations = [{"op": "cast", "field": "v", "to": "json", "on_error": on_error}]
        if drop:
            operations.append({"op": "drop", "fields": ["v"]})
        plan = TransformPlan.from_dict({"operations": operations})
        if stream:
            return list(iter_transformed([{"v": text}], plan))
        return transform_records([{"v": text}], plan).records

    def test_invalid_unicode_and_nesting_obey_null_policy(self):
        cases = ['"\\ud800"', '{"\\udfff":1}', "[" * 64 + "0" + "]" * 64]
        for text in cases:
            for stream in (False, True):
                with self.subTest(text=text, stream=stream):
                    self.assertEqual(
                        self.execute(text, "null", stream=stream), [{"v": None}]
                    )
                    with self.assertRaisesRegex(ValidationError, "Row 1"):
                        self.execute(text, stream=stream)

    def test_dropping_an_invalid_intermediate_cannot_hide_it(self):
        for stream in (False, True):
            with self.assertRaisesRegex(ValidationError, "nesting"):
                self.execute("[" * 64 + "0" + "]" * 64, drop=True, stream=stream)

    def test_maximum_depth_and_surrogate_pairs_are_valid(self):
        self.assertEqual(self.execute('"\\ud83d\\ude00"'), [{"v": "😀"}])
        self.assertEqual(self.execute("[" * 63 + "0" + "]" * 63, drop=True), [{}])


class ReceiptByteTests(unittest.TestCase):
    def test_final_stage_bytes_must_match_actual_output(self):
        plan = TransformPlan.from_dict(
            {"operations": [{"op": "drop", "fields": ["x"]}]}
        )
        result = transform_records([{"x": 1}], plan)
        result.lineage["stages"][-1]["output_bytes"] = 999
        with self.assertRaisesRegex(IntegrityError, "Final stage"):
            verify_result(result, plan)

    def test_empty_and_no_stage_receipts_remain_valid(self):
        for records in ([], [{"x": 1}]):
            plan = TransformPlan.from_dict({"operations": []})
            verify_result(transform_records(records, plan), plan)
