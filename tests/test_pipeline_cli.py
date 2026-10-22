"""Exercise the durable worker through repeated public command invocations."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main


class PipelineCommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"
        self.source = self.root / "input.csv"
        self.source.write_text("id,qty\na,2\n", encoding="utf-8")
        self.plan = self.root / "plan.json"
        self.plan.write_text(
            json.dumps(
                {
                    "version": 1,
                    "steps": [
                        {
                            "id": "read",
                            "kind": "ingest",
                            "config": {"name": "raw", "path": "input.csv"},
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(self.invoke("init")[0], 0)

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(self.workspace), *arguments])
        return status, json.loads(output.getvalue() or errors.getvalue())

    def submit(self, key="run"):
        status, job = self.invoke("pipeline-submit", str(self.plan), "--key", key)
        self.assertEqual(status, 0, job)
        return job

    def test_submit_worker_inspect_and_idempotent_replay(self):
        job = self.submit()
        self.assertEqual(self.submit()["id"], job["id"])
        self.assertEqual(self.invoke("jobs")[1]["jobs"][0]["state"], "pending")
        status, work = self.invoke("worker", "--id", "cli-worker")
        self.assertEqual(status, 0)
        self.assertEqual(work["processed"], 1)
        self.assertEqual(work["jobs"][0]["state"], "succeeded")
        self.assertEqual(self.invoke("job", job["id"])[1]["state"], "succeeded")
        checkpoint = self.invoke("checkpoints", job["id"])[1]["steps"]["read"]
        self.assertEqual(
            self.invoke("rows", checkpoint["dataset_id"])[1]["records"],
            [{"id": "a", "qty": "2"}],
        )
        self.assertGreater(len(self.invoke("job-events", job["id"])[1]["events"]), 2)
        self.assertEqual(self.invoke("worker")[1]["processed"], 0)

    def test_operator_can_retry_dead_job_after_restoring_original_source(self):
        job = self.submit()
        self.source.write_text("id,qty\na,9\n", encoding="utf-8")
        self.assertEqual(self.invoke("worker")[1]["jobs"][0]["state"], "dead")
        self.source.write_text("id,qty\na,2\n", encoding="utf-8")
        self.assertEqual(self.invoke("retry", job["id"])[1]["state"], "pending")
        self.assertEqual(self.invoke("worker")[1]["jobs"][0]["state"], "succeeded")
        self.assertEqual(self.invoke("retry", job["id"])[0], 4)

    def test_cancel_prevents_work_and_bad_arguments_are_structured(self):
        job = self.submit()
        self.assertEqual(self.invoke("cancel", job["id"])[1]["state"], "cancelled")
        self.assertEqual(self.invoke("worker")[1]["processed"], 0)
        for arguments in (
            ("worker", "--max-jobs", "0"),
            ("jobs", "--state", "unknown"),
            ("job-events", job["id"], "--after", "-1"),
        ):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.invoke(*arguments)[0], 2)
