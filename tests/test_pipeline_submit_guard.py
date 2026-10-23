"""Bind submission to reviewed, normalized input identities before queue writes."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main
from batchledger.errors import ValidationError
from batchledger.services.pipeline import prepare_plan
from batchledger.storage import Catalog, Workspace


class SubmissionGuardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"
        Workspace.initialize(self.workspace)
        self.source = self.root / "input.csv"
        self.source.write_text("id,value\na,1\n", encoding="utf-8")
        self.path = self.root / "plan.json"
        self.definition = {
            "version": 1,
            "steps": [
                {
                    "id": "read",
                    "kind": "ingest",
                    "config": {"name": "raw", "path": "input.csv"},
                }
            ],
        }
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.definition), encoding="utf-8")

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(self.workspace), *map(str, arguments)])
        if status:
            self.assertEqual(output.getvalue(), "")
        else:
            self.assertEqual(errors.getvalue(), "")
        return status, json.loads(output.getvalue() or errors.getvalue())

    def check(self):
        status, result = self.invoke("pipeline-check", self.path)
        self.assertEqual(status, 0, result)
        return result

    def submit(self, plan_hash, *options):
        return self.invoke(
            "pipeline-submit",
            self.path,
            "--key",
            "reviewed",
            "--expected-plan-hash",
            plan_hash,
            *options,
        )

    def snapshot(self):
        with Catalog(self.workspace) as catalog:
            return list(catalog.database.connection.iterdump())

    def assert_rejected_without_writes(self, plan_hash):
        before = self.snapshot()
        status, result = self.submit(plan_hash)
        self.assertEqual(status, 4, result)
        self.assertEqual(result["error"], "conflict")
        self.assertEqual(self.snapshot(), before)

    def test_matching_preview_enqueues_and_reuses_request(self):
        checked = self.check()
        status, job = self.submit(checked["plan_hash"])
        self.assertEqual(status, 0, job)
        self.assertEqual(job["plan"], checked["plan"])
        self.assertEqual(self.submit(checked["plan_hash"]), (0, job))
        status, result = self.invoke("worker")
        self.assertEqual(status, 0)
        self.assertEqual(result["jobs"][0]["state"], "succeeded")

    def test_source_byte_change_rejects_then_restoring_bytes_allows_submit(self):
        checked = self.check()
        original = self.source.read_bytes()
        self.source.write_text("id,value\na,2\n", encoding="utf-8")
        self.assert_rejected_without_writes(checked["plan_hash"])
        self.source.write_bytes(original)
        self.assertEqual(self.submit(checked["plan_hash"])[0], 0)

    def test_plan_change_rejects_before_installing_queue(self):
        checked = self.check()
        self.definition["steps"][0]["config"]["name"] = "another-output"
        self.save()
        self.assert_rejected_without_writes(checked["plan_hash"])

    def test_alias_retargeting_is_detected_and_new_preview_can_be_submitted(self):
        with Catalog(self.workspace) as catalog:
            first = catalog.put("first", [{"value": 1}])
            second = catalog.put("second", [{"value": 2}])
            catalog.aliases.set("current", first.id)
        self.definition["steps"] = [
            {
                "id": "select",
                "kind": "transform",
                "config": {
                    "name": "selected",
                    "source": "current",
                    "plan": {"operations": [{"op": "select", "fields": ["value"]}]},
                },
            }
        ]
        self.save()
        checked = self.check()
        with Catalog(self.workspace) as catalog:
            catalog.aliases.set("current", second.id, expected_revision=1)
        self.assert_rejected_without_writes(checked["plan_hash"])
        updated = self.check()
        self.assertNotEqual(updated["plan_hash"], checked["plan_hash"])
        status, job = self.submit(updated["plan_hash"])
        self.assertEqual(status, 0, job)
        self.assertEqual(job["plan"]["steps"][0]["config"]["source"], second.id)

    def test_whitespace_and_json_key_order_do_not_invalidate_preview(self):
        checked = self.check()
        self.path.write_text(
            json.dumps(self.definition, sort_keys=True, indent=4), encoding="utf-8"
        )
        self.assertEqual(self.submit(checked["plan_hash"])[0], 0)

    def test_normalized_preview_plan_is_itself_submittable(self):
        checked = self.check()
        self.definition = checked["plan"]
        self.save()
        self.assertEqual(self.submit(checked["plan_hash"])[0], 0)

    def test_malformed_hash_is_validation_error_without_writes(self):
        before = self.snapshot()
        for value in ("", "a" * 63, "A" * 64, "g" * 64, "a" * 64 + "\n"):
            with self.subTest(value=value):
                status, error = self.submit(value)
                self.assertEqual(status, 2)
                self.assertEqual(error["error"], "validation_error")
        self.assertEqual(self.snapshot(), before)

    def test_python_guard_validates_shape_before_reading_source(self):
        self.source.unlink()
        with Catalog(self.workspace) as catalog:
            for value in (False, 123, [], "bad"):
                with (
                    self.subTest(value=value),
                    self.assertRaisesRegex(ValidationError, "expected_plan_hash"),
                ):
                    prepare_plan(
                        catalog, self.definition, self.root, expected_plan_hash=value
                    )

    def test_omitting_guard_preserves_submission_behavior(self):
        self.check()
        self.source.write_text("id,value\nb,3\n", encoding="utf-8")
        status, _ = self.invoke("pipeline-submit", self.path, "--key", "unpinned")
        self.assertEqual(status, 0)

    def test_plan_hash_does_not_replace_retry_policy_idempotency_check(self):
        checked = self.check()
        self.assertEqual(self.submit(checked["plan_hash"], "--max-attempts", 2)[0], 0)
        before = self.snapshot()
        status, result = self.submit(checked["plan_hash"], "--max-attempts", 3)
        self.assertEqual(status, 4)
        self.assertEqual(result["error"], "conflict")
        self.assertEqual(self.snapshot(), before)
