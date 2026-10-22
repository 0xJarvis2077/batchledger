"""Receipts expose stage-by-stage changes and support independent replay."""

import copy
import hashlib
import unittest

from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError
from batchledger.transform import (
    TransformPlan,
    TransformResult,
    replay_result,
    transform_records,
    verify_result,
)
from batchledger.transform.lineage import records_digest


class LineageTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            {"id": 2, "keep": True},
            {"id": 1, "keep": False},
            {"id": 2, "keep": True},
        ]
        self.plan = TransformPlan.from_dict(
            {
                "operations": [
                    {"op": "filter", "where": {"field": "keep"}},
                    {"op": "dedupe", "keys": ["id"]},
                    {"op": "select", "fields": ["id"]},
                ]
            }
        )
        self.result = transform_records(self.records, self.plan)

    def test_stage_chain_and_row_identity(self):
        lineage = self.result.lineage
        self.assertEqual(lineage["input_count"], 3)
        self.assertEqual(lineage["output_count"], 1)
        self.assertEqual(
            [stage["output_count"] for stage in lineage["stages"]], [2, 1, 1]
        )
        self.assertEqual(lineage["rows"], [{"output_row": 1, "source_rows": [1, 3]}])
        self.assertEqual(lineage["stages"][0]["input_digest"], lineage["input_digest"])
        self.assertEqual(
            lineage["stages"][-1]["output_digest"], lineage["output_digest"]
        )
        verify_result(self.result, self.plan)

    def test_content_digest_is_documented_json_lines(self):
        expected = hashlib.sha256(
            b"".join((canonical_json(row) + "\n").encode() for row in self.records)
        ).hexdigest()
        self.assertEqual(records_digest(self.records), expected)
        self.assertEqual(records_digest([]), hashlib.sha256(b"").hexdigest())

    def test_replay_is_exact_and_deterministic(self):
        actual = replay_result(iter(self.records), self.plan, self.result)
        self.assertEqual(actual, self.result)
        self.assertIsNot(actual.records, self.result.records)

    def test_replay_detects_changed_input_even_if_filtered_out(self):
        changed = copy.deepcopy(self.records)
        changed[1]["id"] = 99
        with self.assertRaisesRegex(IntegrityError, "Replay"):
            replay_result(changed, self.plan, self.result)

    def test_modified_output_fails_receipt(self):
        changed = copy.deepcopy(self.result)
        changed.records[0]["id"] = 100
        with self.assertRaisesRegex(IntegrityError, "receipt"):
            verify_result(changed)

    def test_receipt_requires_known_fields(self):
        for change in (
            lambda value: value.pop("version"),
            lambda value: value.update(extra=True),
        ):
            lineage = copy.deepcopy(self.result.lineage)
            change(lineage)
            with self.assertRaises(IntegrityError):
                verify_result(TransformResult(self.result.records, lineage))

    def test_receipt_validates_source_identifiers(self):
        for sources in ([0], [4], [True], [3, 1], [1, 1], "1"):
            lineage = copy.deepcopy(self.result.lineage)
            lineage["rows"][0]["source_rows"] = sources
            with self.subTest(sources=sources), self.assertRaises(IntegrityError):
                verify_result(TransformResult(self.result.records, lineage))

    def test_receipt_rejects_missing_or_disordered_rows(self):
        for mappings in (
            [],
            [{"output_row": 0, "source_rows": [1]}],
            [{"output_row": 1}],
            None,
        ):
            lineage = dict(self.result.lineage, rows=mappings)
            with self.subTest(mappings=mappings), self.assertRaises(IntegrityError):
                verify_result(TransformResult(self.result.records, lineage))

    def test_stage_chain_tampering_detected(self):
        for key, value in (
            ("index", 3),
            ("input_count", 999),
            ("input_digest", "0" * 64),
            ("output_digest", "0" * 64),
            ("operation_digest", "bad"),
            ("output_bytes", -1),
            ("op", None),
        ):
            lineage = copy.deepcopy(self.result.lineage)
            lineage["stages"][1][key] = value
            with self.subTest(key=key), self.assertRaises(IntegrityError):
                verify_result(TransformResult(self.result.records, lineage), self.plan)

    def test_wrong_plan_is_rejected(self):
        other = TransformPlan.from_dict({"operations": []})
        with self.assertRaisesRegex(IntegrityError, "different plan"):
            verify_result(self.result, other)

    def test_empty_identity_receipt(self):
        plan = TransformPlan.from_dict({"operations": []})
        result = transform_records([], plan)
        verify_result(result, plan)
        self.assertEqual(
            result.lineage["input_digest"], result.lineage["output_digest"]
        )
        self.assertEqual(result.lineage["rows"], [])

    def test_invalid_scalar_receipt_types(self):
        for key, value in (
            ("version", True),
            ("input_count", False),
            ("output_count", -1),
            ("input_digest", "xyz"),
            ("output_bytes", "1"),
            ("stages", None),
        ):
            lineage = dict(self.result.lineage, **{key: value})
            with self.subTest(key=key), self.assertRaises(IntegrityError):
                verify_result(TransformResult(self.result.records, lineage))
