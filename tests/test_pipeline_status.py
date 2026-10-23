"""Operational counts reflect all jobs and never advance their lifecycle."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main
from batchledger.errors import IntegrityError, ValidationError
from batchledger.pipeline import JobQueue, RetryPolicy
from batchledger.pipeline.inspection import queue_status
from batchledger.storage import Catalog, Workspace


class QueueStatusTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.database = self.catalog.database
        self.plan = {"version": 1, "steps": [{"id": "work", "kind": "noop"}]}

    def invoke(self):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(["--workspace", str(self.workspace), "queue-status"])
        self.assertEqual((code, errors.getvalue()), (0, ""))
        return json.loads(output.getvalue())

    def test_unused_workspace_reports_zero_without_installing_queue(self):
        before = list(self.database.connection.execute("SELECT * FROM sqlite_master"))
        result = self.invoke()
        self.assertEqual(result["total"], 0)
        self.assertEqual(set(result["states"].values()), {0})
        self.assertIsNone(result["pending"]["oldest_ready_at"])
        self.assertIsNone(result["pending"]["next_available_at"])
        self.assertIsNone(result["running"]["next_lease_expiry"])
        self.assertEqual(
            list(self.database.connection.execute("SELECT * FROM sqlite_master")),
            before,
        )

    def test_empty_installed_queue_has_same_contract(self):
        empty = queue_status(self.database, now=10)
        queue = JobQueue(self.database)
        self.assertEqual(queue.status(now=10), empty)

    def test_all_states_and_exact_deadlines_are_counted_without_recovery(self):
        queue = JobQueue(self.database)
        dead = queue.enqueue(self.plan, "dead", now=0)
        lease = queue.claim("worker", now=0)
        queue.fail(lease, "failed", now=1, retryable=False)
        done = queue.enqueue(self.plan, "done", now=1)
        lease = queue.claim("worker", now=1)
        queue.checkpoint(lease, "work", {}, now=2)
        queue.complete(lease, {}, now=2)
        cancelled = queue.enqueue(self.plan, "cancelled", now=2)
        queue.cancel(cancelled.id, now=2)
        expired = queue.enqueue(self.plan, "expired", now=2)
        queue.claim("lost-worker", now=2, lease_seconds=8)
        live = queue.enqueue(self.plan, "live", now=3)
        queue.claim("live-worker", now=3, lease_seconds=100)
        queue.enqueue(self.plan, "ready-earlier", now=4)
        queue.enqueue(self.plan, "ready-now", now=10)
        queue.enqueue(self.plan, "later", now=20)
        queue.enqueue(self.plan, "even-later", now=30)
        before = list(self.database.connection.iterdump())
        result = queue.status(now=10)
        self.assertEqual(result["observed_at"], 10)
        self.assertEqual(result["total"], 9)
        self.assertEqual(
            result["states"],
            {"pending": 4, "running": 2, "succeeded": 1, "dead": 1, "cancelled": 1},
        )
        self.assertEqual(
            result["pending"],
            {"ready": 2, "delayed": 2, "oldest_ready_at": 4, "next_available_at": 20},
        )
        self.assertEqual(
            result["running"], {"active": 1, "expired": 1, "next_lease_expiry": 103}
        )
        self.assertEqual(list(self.database.connection.iterdump()), before)
        self.assertEqual(queue.get(expired.id).state, "running")
        self.assertEqual(queue.get(live.id).state, "running")
        self.assertEqual(queue.get(dead.id).state, "dead")
        self.assertEqual(queue.get(done.id).state, "succeeded")

    def test_retry_delay_becomes_ready_at_deadline(self):
        queue = JobQueue(self.database)
        queue.enqueue(
            self.plan, "retry", now=0, retry_policy=RetryPolicy(base_delay=10)
        )
        lease = queue.claim("worker", now=0)
        queue.fail(lease, "temporary", now=2)
        self.assertEqual(
            queue.status(now=11)["pending"],
            {
                "ready": 0,
                "delayed": 1,
                "oldest_ready_at": None,
                "next_available_at": 12,
            },
        )
        self.assertEqual(
            queue.status(now=12)["pending"],
            {
                "ready": 1,
                "delayed": 0,
                "oldest_ready_at": 12,
                "next_available_at": None,
            },
        )

    def test_counts_are_not_limited_to_one_job_page(self):
        queue = JobQueue(self.database)
        for index in range(1001):
            queue.enqueue(self.plan, str(index), now=0)
        result = self.invoke()
        self.assertEqual(result["total"], 1001)
        self.assertEqual(result["pending"]["ready"], 1001)
        self.assertEqual(result["states"]["pending"], 1001)

    def test_clock_is_sampled_once_and_invalid_timestamps_are_rejected(self):
        calls = []

        def clock():
            calls.append(True)
            return 123

        queue = JobQueue(self.database, clock=clock)
        self.assertEqual(queue.status()["observed_at"], 123)
        self.assertEqual(len(calls), 1)
        for now in (True, -1, "1", float("nan"), float("inf")):
            with self.subTest(now=now), self.assertRaises(ValidationError):
                queue_status(self.database, now=now)

    def test_unknown_queue_version_is_not_reported_as_healthy_empty_queue(self):
        JobQueue(self.database)
        self.database.connection.execute("UPDATE pipeline_schema SET version=99")
        with self.assertRaises(IntegrityError):
            queue_status(self.database, now=10)

    def test_missing_version_row_is_an_integrity_error(self):
        JobQueue(self.database)
        self.database.connection.execute("DELETE FROM pipeline_schema")
        with self.assertRaises(IntegrityError):
            queue_status(self.database, now=10)
