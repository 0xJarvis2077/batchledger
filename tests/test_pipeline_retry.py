"""Retry schedules, expiry recovery and terminal decisions are durable facts."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ConflictError, LeaseError, ValidationError
from batchledger.pipeline import JobQueue, RetryPolicy
from batchledger.storage.database import Database


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.database = Database(Path(self.folder.name) / "catalog.db")
        self.addCleanup(self.database.close)
        self.queue = JobQueue(self.database)
        self.plan = {"version": 1, "steps": [{"id": "work", "kind": "x"}]}

    def test_exponential_schedule_and_attempt_exhaustion(self):
        job = self.queue.enqueue(
            self.plan,
            "one",
            now=0,
            retry_policy=RetryPolicy(max_attempts=3, base_delay=2, max_delay=3),
        )
        first = self.queue.claim("w", now=0)
        pending = self.queue.fail(first, "first", now=1)
        self.assertEqual(pending.available_at, 3)
        self.assertIsNone(self.queue.claim("w", now=2))
        second = self.queue.claim("w", now=3)
        self.assertEqual(second.attempt, 2)
        self.assertEqual(self.queue.fail(second, "second", now=4).available_at, 7)
        third = self.queue.claim("w", now=7)
        self.assertEqual(self.queue.fail(third, "third", now=8).state, "dead")
        self.assertIsNone(self.queue.claim("w", now=100))
        self.assertEqual(self.queue.get(job.id).last_error, "third")

    def test_nonretryable_failure_stops_immediately(self):
        self.queue.enqueue(self.plan, "one", now=0)
        lease = self.queue.claim("w", now=0)
        result = self.queue.fail(lease, "invalid plan handler", now=1, retryable=False)
        self.assertEqual(result.state, "dead")
        self.assertEqual(result.attempts, 1)

    def test_expiry_recovery_preserves_completed_steps(self):
        job = self.queue.enqueue(self.plan, "one", now=0)
        lease = self.queue.claim("w", now=0, lease_seconds=5)
        self.queue.checkpoint(lease, "work", {"id": "snapshot"}, now=1)
        self.assertEqual(self.queue.recover(now=5), 1)
        self.assertEqual(self.queue.recover(now=5), 0)
        self.assertEqual(self.queue.checkpoints(job.id), {"work": {"id": "snapshot"}})
        self.assertEqual(self.queue.get(job.id).available_at, 6)
        renewed = self.queue.claim("new", now=6)
        self.assertEqual(
            self.queue.complete(renewed, {"id": "snapshot"}, now=7).state, "succeeded"
        )

    def test_expiry_can_exhaust_attempt_budget(self):
        job = self.queue.enqueue(
            self.plan, "one", now=0, retry_policy=RetryPolicy(max_attempts=1)
        )
        self.queue.claim("w", now=0, lease_seconds=1)
        self.queue.recover(now=1)
        self.assertEqual(self.queue.get(job.id).state, "dead")

    def test_manual_retry_resets_budget_and_fences_old_worker(self):
        job = self.queue.enqueue(
            self.plan, "one", now=0, retry_policy=RetryPolicy(max_attempts=1)
        )
        stale = self.queue.claim("w", now=0)
        self.queue.checkpoint(stale, "work", {"done": True}, now=1)
        self.queue.fail(stale, "failed after checkpoint", now=2)
        reopened = self.queue.retry(job.id, now=3)
        self.assertEqual(reopened.attempts, 0)
        self.assertGreater(reopened.generation, stale.generation)
        current = self.queue.claim("new", now=3)
        with self.assertRaises(LeaseError):
            self.queue.complete(stale, {}, now=4)
        self.assertEqual(
            self.queue.complete(current, {"done": True}, now=4).state, "succeeded"
        )

    def test_success_cannot_be_cancelled_or_retried(self):
        job = self.queue.enqueue(self.plan, "one", now=0)
        lease = self.queue.claim("w", now=0)
        self.queue.checkpoint(lease, "work", {}, now=1)
        self.queue.complete(lease, {}, now=2)
        with self.assertRaises(ConflictError):
            self.queue.cancel(job.id, now=3)
        with self.assertRaises(ConflictError):
            self.queue.retry(job.id, now=3)

    def test_failure_and_recovery_options_are_validated(self):
        self.queue.enqueue(self.plan, "one", now=0)
        lease = self.queue.claim("w", now=0)
        for error in ("", "x" * 2001, None):
            with self.assertRaises(ValidationError):
                self.queue.fail(lease, error, now=1)
        with self.assertRaises(ValidationError):
            self.queue.fail(lease, "error", now=1, retryable=1)
        with self.assertRaises(ValidationError):
            self.queue.recover(now=1, limit=0)
