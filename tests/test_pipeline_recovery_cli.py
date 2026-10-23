"""Recover abandoned leases without claiming work or invoking processors."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import time
import unittest

from batchledger.cli import main
from batchledger.errors import LeaseError
from batchledger.pipeline import JobQueue, RetryPolicy
from batchledger.storage import Catalog, Workspace


class LeaseRecoveryCommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.queue = JobQueue(self.catalog.database)
        self.plan = {"version": 1, "steps": [{"id": "work", "kind": "unregistered"}]}

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(self.workspace), *arguments])
        if status:
            self.assertEqual(output.getvalue(), "")
        return status, json.loads(output.getvalue() or errors.getvalue())

    def abandon(self, key, *, max_attempts=3):
        past = 100.0
        job = self.queue.enqueue(
            self.plan,
            key,
            now=past,
            retry_policy=RetryPolicy(max_attempts=max_attempts, base_delay=0),
        )
        lease = self.queue.claim("abandoned", now=past, lease_seconds=10)
        self.assertEqual(lease.job_id, job.id)
        return job, lease

    def test_recovery_retains_checkpoint_and_fences_old_worker_without_execution(self):
        job, lease = self.abandon("checkpoint")
        self.queue.checkpoint(lease, "work", {"artifact": "preserved"}, now=101)
        before = self.catalog.summary()
        status, result = self.invoke("recover-jobs")
        self.assertEqual(status, 0)
        self.assertEqual(result, {"recovered": 1})
        recovered = self.queue.get(job.id)
        self.assertEqual(recovered.state, "pending")
        self.assertEqual(recovered.attempts, 1)
        self.assertEqual(
            self.queue.checkpoints(job.id), {"work": {"artifact": "preserved"}}
        )
        self.assertEqual(self.catalog.summary(), before)
        with self.assertRaises(LeaseError):
            self.queue.complete(lease, {"stale": True})
        self.assertEqual(self.invoke("recover-jobs")[1], {"recovered": 0})

    def test_exhausted_attempt_budget_becomes_dead_instead_of_requeued(self):
        job, _ = self.abandon("exhausted", max_attempts=1)
        self.assertEqual(self.invoke("recover-jobs")[1], {"recovered": 1})
        self.assertEqual(self.queue.get(job.id).state, "dead")

    def test_live_and_terminal_jobs_are_not_changed(self):
        now = time.time()
        live = self.queue.enqueue(self.plan, "live", now=now)
        lease = self.queue.claim("active", now=now, lease_seconds=3600)
        cancelled = self.queue.enqueue(self.plan, "cancelled", now=now)
        self.queue.cancel(cancelled.id, now=now)
        before = (
            self.queue.get(live.id),
            self.queue.get(cancelled.id),
            self.queue.events(live.id),
        )
        self.assertEqual(self.invoke("recover-jobs")[1], {"recovered": 0})
        self.assertEqual(
            (
                self.queue.get(live.id),
                self.queue.get(cancelled.id),
                self.queue.events(live.id),
            ),
            before,
        )
        self.assertEqual(
            self.queue.heartbeat(lease, lease_seconds=3600).job_id, live.id
        )

    def test_limit_bounds_work_and_repeated_calls_drain_only_expired_leases(self):
        jobs = [self.abandon(f"expired-{i}")[0] for i in range(3)]
        self.assertEqual(
            self.invoke("recover-jobs", "--limit", "2")[1], {"recovered": 2}
        )
        self.assertEqual(
            sum(self.queue.get(job.id).state == "pending" for job in jobs), 2
        )
        self.assertEqual(
            self.invoke("recover-jobs", "--limit", "2")[1], {"recovered": 1}
        )
        self.assertEqual(self.invoke("recover-jobs")[1], {"recovered": 0})

    def test_invalid_limit_does_not_recover_any_lease(self):
        job, _ = self.abandon("invalid")
        before = self.queue.get(job.id)
        for limit in ("0", "-1", "1001"):
            with self.subTest(limit=limit):
                status, result = self.invoke("recover-jobs", "--limit", limit)
                self.assertEqual(status, 2)
                self.assertEqual(result["error"], "validation_error")
        self.assertEqual(self.queue.get(job.id), before)
