"""Complete transformation previews preserve publication semantics without writes."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main
from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.services.transform import (
    preview_transform,
    replay_transform,
    run_transform,
)
from batchledger.storage import Catalog, Workspace
from batchledger.transform import TransformPlan, transform_records


class TransformPreviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.rows = [{"id": "b", "qty": "2"}, {"id": "a", "qty": "3"}]
        self.source = self.catalog.put("input", self.rows)
        self.catalog.aliases.set("current", self.source.id)
        self.definition = {
            "operations": [{"op": "cast", "field": "qty", "to": "integer"}]
        }
        self.plan = TransformPlan.from_dict(self.definition)
        self.path = self.root / "plan.json"
        self.path.write_text(json.dumps(self.definition), encoding="utf-8")

    def snapshot(self):
        return list(self.catalog.database.connection.iterdump())

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(self.workspace), *map(str, arguments)])
        return status, output.getvalue(), errors.getvalue()

    def test_preview_matches_engine_and_published_evidence_without_writes(self):
        before = self.snapshot()
        report = preview_transform(self.catalog, "current", self.plan)
        self.assertEqual(self.snapshot(), before)
        expected = transform_records(self.rows, self.plan)
        for key, value in expected.lineage.items():
            if key != "rows":
                self.assertEqual(report[key], value)
        self.assertEqual(report["source_id"], self.source.id)
        self.assertTrue(report["complete"])
        self.assertEqual(
            report["sample"],
            [
                {"output_row": i, "record": row}
                for i, row in enumerate(expected.records, 1)
            ],
        )
        self.assertEqual(report["sample_omitted"], 0)
        self.assertNotIn("rows", report)
        self.assertNotIn("records", report)
        publication = run_transform(self.catalog, self.source.id, "approved", self.plan)
        self.assertEqual(publication["content_hash"], report["output_digest"])
        self.assertEqual(publication["row_count"], report["output_count"])
        self.assertTrue(
            replay_transform(self.catalog, publication["dataset_id"])["replayed"]
        )

    def test_cli_default_and_zero_samples_preserve_complete_receipts(self):
        before = self.snapshot()
        status, output, errors = self.invoke("transform-check", "current", self.path)
        self.assertEqual((status, errors), (0, ""))
        default = json.loads(output)
        self.assertEqual(default["sample_limit"], 5)
        self.assertEqual(default["output_count"], 2)
        status, output, errors = self.invoke(
            "transform-check", "current", self.path, "--sample-limit", 0
        )
        self.assertEqual((status, errors), (0, ""))
        zero = json.loads(output)
        for key in (
            "input_count",
            "input_digest",
            "output_count",
            "output_digest",
            "output_bytes",
            "stages",
        ):
            self.assertEqual(zero[key], default[key])
        self.assertEqual(
            (zero["sample"], zero["sample_bytes"], zero["sample_omitted"]), ([], 2, 2)
        )
        self.assertEqual(self.snapshot(), before)

    def test_existing_publication_and_replay_commands_match_the_preview(self):
        status, output, errors = self.invoke("transform-check", "current", self.path)
        self.assertEqual((status, errors), (0, ""))
        preview = json.loads(output)
        status, output, errors = self.invoke(
            "transform", preview["source_id"], "approved", self.path
        )
        self.assertEqual((status, errors), (0, ""))
        publication = json.loads(output)
        self.assertEqual(publication["content_hash"], preview["output_digest"])
        self.assertEqual(publication["row_count"], preview["output_count"])
        status, output, errors = self.invoke(
            "replay-transform", publication["dataset_id"]
        )
        self.assertEqual((status, errors), (0, ""))
        self.assertTrue(json.loads(output)["replayed"])

    def test_sample_count_limit_is_inclusive_and_preserves_order(self):
        source = self.catalog.put("many", [{"i": i} for i in range(101)])
        plan = TransformPlan.from_dict({"operations": []})
        for limit in (0, 1, 5, 100):
            with self.subTest(limit=limit):
                report = preview_transform(self.catalog, source.id, plan, limit)
                self.assertEqual(
                    [item["record"]["i"] for item in report["sample"]],
                    list(range(limit)),
                )
                self.assertEqual(report["sample_omitted"], 101 - limit)
                self.assertEqual(report["output_count"], 101)

    def test_invalid_sample_limits_fail_before_source_access(self):
        for limit in (-1, 101, True, None, 1.5, "5"):
            with (
                self.subTest(limit=limit),
                patch.object(
                    self.catalog,
                    "resolve",
                    side_effect=AssertionError("source accessed"),
                ),
            ):
                with self.assertRaisesRegex(ValidationError, "sample_limit"):
                    preview_transform(self.catalog, "current", self.plan, limit)
        for limit in (-1, 101):
            status, output, errors = self.invoke(
                "transform-check", "current", self.path, "--sample-limit", limit
            )
            self.assertEqual((status, output), (2, ""))
            self.assertEqual(json.loads(errors)["error"], "validation_error")

    def test_sample_byte_budget_includes_envelope_and_array_at_exact_boundary(self):
        limit = 1048576
        overhead = len(
            canonical_json([{"output_row": 1, "record": {"v": ""}}]).encode()
        )
        plan = TransformPlan.from_dict({"operations": []})
        for extra in (0, 1):
            with self.subTest(extra=extra):
                source = self.catalog.put(
                    "wide", [{"v": "x" * (limit - overhead + extra)}]
                )
                report = preview_transform(self.catalog, source.id, plan)
                self.assertEqual(report["sample_byte_limit"], limit)
                self.assertEqual(
                    report["sample_bytes"],
                    len(canonical_json(report["sample"]).encode()),
                )
                self.assertEqual(len(report["sample"]), 1 - extra)
                self.assertEqual(report["sample_omitted"], extra)
                if not extra:
                    self.assertEqual(report["sample_bytes"], limit)

    def test_sample_bytes_count_utf8_and_json_escapes(self):
        overhead = len(
            canonical_json([{"output_row": 1, "record": {"v": ""}}]).encode()
        )
        available = 1048576 - overhead
        piece = '😀\n"'
        piece_size = len(canonical_json(piece).encode()) - 2
        value = piece * (available // piece_size) + "a" * (available % piece_size)
        source = self.catalog.put("unicode", [{"v": value}])
        report = preview_transform(
            self.catalog, source.id, TransformPlan.from_dict({"operations": []})
        )
        self.assertEqual(report["sample_bytes"], 1048576)
        self.assertEqual(report["sample"][0]["record"], {"v": value})

    def test_multiple_sample_rows_reserve_comma_bytes(self):
        empty = [{"output_row": i, "record": {"v": ""}} for i in (1, 2)]
        payload_bytes = 1048576 - len(canonical_json(empty).encode())
        rows = [
            {"v": "x" * (payload_bytes // 2)},
            {"v": "y" * (payload_bytes - payload_bytes // 2)},
            {"v": "small"},
        ]
        source = self.catalog.put("two-wide", rows)
        report = preview_transform(
            self.catalog, source.id, TransformPlan.from_dict({"operations": []})
        )
        self.assertEqual(
            (len(report["sample"]), report["sample_bytes"], report["sample_omitted"]),
            (2, 1048576, 1),
        )

    def test_sample_is_a_prefix_and_never_skips_a_row_that_does_not_fit(self):
        rows = [{"v": "first"}, {"v": "x" * (1048576 - 10)}, {"v": "last"}]
        source = self.catalog.put("prefix", rows)
        report = preview_transform(
            self.catalog, source.id, TransformPlan.from_dict({"operations": []})
        )
        self.assertEqual(report["sample"], [{"output_row": 1, "record": rows[0]}])
        self.assertEqual(report["sample_omitted"], 2)
        self.assertEqual(report["output_count"], 3)

    def test_late_bad_row_fails_even_with_no_or_one_sample_and_does_not_write(self):
        source = self.catalog.put("bad", [{"qty": "2"}, {"qty": "bad"}])
        before = self.snapshot()
        for limit in (0, 1):
            with self.subTest(limit=limit):
                status, output, errors = self.invoke(
                    "transform-check", source.id, self.path, "--sample-limit", limit
                )
                self.assertEqual((status, output), (2, ""))
                self.assertIn("Row 2", json.loads(errors)["message"])
        self.assertEqual(self.snapshot(), before)

    def test_row_and_byte_limits_do_not_publish_partial_preview(self):
        before = self.snapshot()
        for limit in ({"max_rows": 1}, {"max_bytes": 1}):
            self.path.write_text(
                json.dumps({**self.definition, **limit}), encoding="utf-8"
            )
            status, output, errors = self.invoke(
                "transform-check", "current", self.path, "--sample-limit", 0
            )
            self.assertEqual((status, output), (2, ""))
            self.assertIn("max_", json.loads(errors)["message"])
        self.assertEqual(self.snapshot(), before)

    def test_empty_and_fully_filtered_outputs_are_complete(self):
        empty = self.catalog.put("empty", [])
        drop_all = TransformPlan.from_dict(
            {"operations": [{"op": "filter", "where": {"literal": False}}]}
        )
        for source in (empty, self.source):
            report = preview_transform(self.catalog, source.id, drop_all)
            self.assertTrue(report["complete"])
            self.assertEqual(report["input_count"], source.row_count)
            self.assertEqual(
                (report["output_count"], report["sample"], report["sample_omitted"]),
                (0, [], 0),
            )

    def test_sort_lookup_and_aggregate_execute_against_all_input_rows(self):
        plan = TransformPlan.from_dict(
            {
                "operations": [
                    {"op": "cast", "field": "qty", "to": "integer"},
                    {
                        "op": "lookup",
                        "left_keys": ["id"],
                        "right_keys": ["id"],
                        "records": [
                            {"id": "a", "region": "north"},
                            {"id": "b", "region": "south"},
                        ],
                        "select": {"region": "region"},
                    },
                    {
                        "op": "group",
                        "by": ["region"],
                        "aggregations": {"units": {"op": "sum", "field": "qty"}},
                    },
                    {"op": "sort", "by": [{"field": "units", "descending": True}]},
                ]
            }
        )
        report = preview_transform(self.catalog, self.source.id, plan, 1)
        self.assertEqual(
            report["sample"],
            [{"output_row": 1, "record": {"region": "north", "units": 3}}],
        )
        self.assertEqual(
            (report["input_count"], report["output_count"], report["sample_omitted"]),
            (2, 2, 1),
        )
        self.assertEqual(
            [stage["op"] for stage in report["stages"]],
            ["cast", "lookup", "group", "sort"],
        )
        global_sum = TransformPlan.from_dict(
            {
                "operations": [
                    self.definition["operations"][0],
                    {
                        "op": "group",
                        "by": [],
                        "aggregations": {"units": {"op": "sum", "field": "qty"}},
                    },
                ]
            }
        )
        self.assertEqual(
            preview_transform(self.catalog, self.source.id, global_sum, 1)["sample"][0][
                "record"
            ],
            {"units": 5},
        )

    def test_inline_lookup_data_is_frozen_and_changes_the_plan_identity(self):
        definition = {
            "operations": [
                {
                    "op": "lookup",
                    "left_keys": ["id"],
                    "right_keys": ["id"],
                    "records": [{"id": "a", "value": "old"}],
                    "select": {"value": "label"},
                }
            ]
        }
        plan = TransformPlan.from_dict(definition)
        definition["operations"][0]["records"][0]["value"] = "new"
        original = preview_transform(self.catalog, self.source.id, plan)
        updated = preview_transform(
            self.catalog, self.source.id, TransformPlan.from_dict(definition)
        )
        self.assertNotEqual(original["plan_digest"], updated["plan_digest"])
        self.assertEqual(original["sample"][1]["record"]["label"], "old")
        self.assertEqual(updated["sample"][1]["record"]["label"], "new")
        self.assertNotEqual(original["output_digest"], updated["output_digest"])

    def test_duplicate_lookup_keys_fail_before_catalog_is_opened(self):
        self.path.write_text(
            json.dumps(
                {
                    "operations": [
                        {
                            "op": "lookup",
                            "left_keys": ["id"],
                            "right_keys": ["id"],
                            "records": [
                                {"id": "a", "value": 1},
                                {"id": "a", "value": 2},
                            ],
                            "select": {"value": "label"},
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        with patch(
            "batchledger.commands.transform.Catalog",
            side_effect=AssertionError("catalog opened"),
        ):
            status, output, errors = self.invoke(
                "transform-check", "current", self.path
            )
        self.assertEqual((status, output), (2, ""))
        self.assertIn("unique", json.loads(errors)["message"])

    def test_alias_is_resolved_before_processing_and_not_read_again(self):
        replacement = self.catalog.put("replacement", [{"qty": "999"}])
        original_verify = self.catalog.datasets.verify

        def replace_alias(identifier):
            self.catalog.aliases.set("current", replacement.id, expected_revision=1)
            return original_verify(identifier)

        with patch.object(self.catalog.datasets, "verify", side_effect=replace_alias):
            report = preview_transform(self.catalog, "current", self.plan)
        self.assertEqual(report["source_id"], self.source.id)
        self.assertEqual(report["input_count"], 2)
        self.assertEqual([item["record"]["qty"] for item in report["sample"]], [2, 3])

    def test_corrupt_header_and_record_digest_fail_with_integrity_status(self):
        self.catalog.database.connection.execute(
            "UPDATE datasets SET row_count=row_count+1 WHERE id=?", (self.source.id,)
        )
        try:
            with self.assertRaises(IntegrityError):
                preview_transform(self.catalog, self.source.id, self.plan)
        finally:
            self.catalog.database.connection.execute(
                "UPDATE datasets SET row_count=? WHERE id=?",
                (self.source.row_count, self.source.id),
            )
        self.catalog.database.connection.execute(
            "UPDATE records SET digest='broken' WHERE dataset_id=?", (self.source.id,)
        )
        with self.assertRaises(IntegrityError):
            preview_transform(self.catalog, self.source.id, self.plan)
        status, output, errors = self.invoke(
            "transform-check", self.source.id, self.path
        )
        self.assertEqual((status, output), (5, ""))
        self.assertEqual(json.loads(errors)["error"], "integrity_error")

    def test_different_records_after_verification_do_not_produce_success(self):
        with patch.object(self.catalog, "records", return_value=iter([{"qty": "7"}])):
            with self.assertRaisesRegex(IntegrityError, "catalog hash"):
                preview_transform(self.catalog, self.source.id, self.plan)

    def test_preview_cannot_call_catalog_put(self):
        with patch.object(
            self.catalog, "put", side_effect=AssertionError("publication")
        ):
            report = preview_transform(self.catalog, self.source.id, self.plan)
        self.assertEqual(report["output_count"], 2)

    def test_source_iterator_is_closed_when_transformation_fails(self):
        active = []

        def records(*args, **kwargs):
            active.append(True)
            try:
                yield {"qty": "2"}
                yield {"qty": "bad"}
            finally:
                active.pop()

        with patch.object(self.catalog, "records", side_effect=records):
            with self.assertRaises(ValidationError):
                preview_transform(self.catalog, self.source.id, self.plan)
        self.assertEqual(active, [])

    def test_invalid_and_oversized_plans_fail_for_preview_and_publication(self):
        before = self.snapshot()
        for raw in (
            b"{",
            b"[]",
            b'{"operations":[],"unknown":1}',
            b" " * (8 * 1048576 + 1),
        ):
            self.path.write_bytes(raw)
            for arguments in (
                ("transform-check", "current", self.path),
                ("transform", "current", "out", self.path),
            ):
                with self.subTest(size=len(raw), command=arguments[0]):
                    status, output, errors = self.invoke(*arguments)
                    self.assertEqual((status, output), (2, ""))
                    self.assertEqual(json.loads(errors)["error"], "validation_error")
        self.assertEqual(self.snapshot(), before)

    def test_plan_admission_bounds_actual_read_without_stat(self):
        self.path.write_bytes(b" " * (8 * 1048576 + 1))
        with patch.object(Path, "stat", side_effect=AssertionError("must bound read")):
            status, output, errors = self.invoke(
                "transform-check", "current", self.path
            )
        self.assertEqual((status, output), (2, ""))
        self.assertIn("8 MiB", json.loads(errors)["message"])

    def test_missing_source_uses_existing_not_found_status(self):
        status, output, errors = self.invoke("transform-check", "missing", self.path)
        self.assertEqual((status, output), (3, ""))
        self.assertEqual(json.loads(errors)["error"], "not_found")
