"""Fencing rejects stale workers before they can mutate any shared publication."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ConflictError, LeaseError, ValidationError
from batchledger.pipeline import JobQueue, PipelinePlan, RetryPolicy
from batchledger.storage.database import Database


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.database = Database(Path(self.folder.name) / "catalog.db")
        self.addCleanup(self.database.close)
        self.queue = JobQueue(self.database)
        self.plan = PipelinePlan.from_dict(
            {
                "version": 1,
                "steps": [
                    {"id": "read", "kind": "x"},
                    {"id": "save", "kind": "x", "depends_on": ["read"]},
                ],
            }
        )
        self.job = self.queue.enqueue(
            self.plan, "one", now=0, retry_policy=RetryPolicy(base_delay=0, max_delay=0)
        )

    def claim(self):
        return self.queue.claim("worker", now=0, lease_seconds=10)

    def test_only_one_live_lease_can_be_claimed(self):
        lease = self.claim()
        self.assertEqual(lease.job_id, self.job.id)
        self.assertEqual(lease.attempt, 1)
        self.assertEqual(lease.generation, 1)
        self.assertIsNone(self.queue.claim("other", now=1))

    def test_heartbeat_extends_without_shortening_existing_lease(self):
        lease = self.claim()
        extended = self.queue.heartbeat(lease, now=5, lease_seconds=20)
        self.assertEqual(extended.expires_at, 25)
        self.assertEqual(
            self.queue.heartbeat(lease, now=6, lease_seconds=1).expires_at, 25
        )
        self.queue.checkpoint(lease, "read", {}, now=15)

    def test_exact_expiry_is_already_invalid(self):
        lease = self.claim()
        for action in (
            lambda: self.queue.heartbeat(lease, now=10),
            lambda: self.queue.checkpoint(lease, "read", {}, now=10),
            lambda: self.queue.complete(lease, {}, now=10),
            lambda: self.queue.fail(lease, "failed", now=10),
        ):
            with self.assertRaises(LeaseError):
                action()
        self.assertEqual(self.queue.checkpoints(self.job.id), {})

    def test_token_generation_worker_and_attempt_are_all_fenced(self):
        lease = self.claim()
        for forged in (
            replace(lease, token="wrong"),
            replace(lease, generation=0),
            replace(lease, worker="other"),
            replace(lease, attempt=99),
            replace(lease, job_id="missing"),
        ):
            with self.subTest(forged=forged), self.assertRaises(LeaseError):
                self.queue.checkpoint(forged, "read", {}, now=1)

    def test_reclaimed_worker_cannot_publish_over_new_generation(self):
        first = self.claim()
        second = self.queue.claim("new-worker", now=10, lease_seconds=20)
        self.assertGreater(second.generation, first.generation)
        self.assertNotEqual(second.token, first.token)
        for action in (
            lambda: self.queue.heartbeat(first, now=11),
            lambda: self.queue.checkpoint(first, "read", {"stale": True}, now=11),
            lambda: self.queue.fail(first, "stale failure", now=11),
            lambda: self.queue.complete(first, {"stale": True}, now=11),
        ):
            with self.assertRaises(LeaseError):
                action()
        self.queue.checkpoint(second, "read", {"current": True}, now=11)
        self.assertEqual(
            self.queue.checkpoints(self.job.id), {"read": {"current": True}}
        )

    def test_checkpoints_require_dependencies_and_known_steps(self):
        lease = self.claim()
        with self.assertRaises(ConflictError):
            self.queue.checkpoint(lease, "save", {}, now=1)
        with self.assertRaises(ValidationError):
            self.queue.checkpoint(lease, "unknown", {}, now=1)

    def test_checkpoint_replay_is_immutable_and_idempotent(self):
        lease = self.claim()
        self.queue.checkpoint(lease, "read", {"value": 1}, now=1)
        self.queue.checkpoint(lease, "read", {"value": 1}, now=2)
        with self.assertRaises(ConflictError):
            self.queue.checkpoint(lease, "read", {"value": 2}, now=2)
        self.assertEqual(
            [event.kind for event in self.queue.events(self.job.id)].count(
                "checkpointed"
            ),
            1,
        )

    def test_all_steps_required_before_final_publication(self):
        lease = self.claim()
        with self.assertRaises(ConflictError):
            self.queue.complete(lease, {}, now=1)
        self.queue.checkpoint(lease, "read", {"id": 1}, now=1)
        with self.assertRaises(ConflictError):
            self.queue.complete(lease, {}, now=2)
        self.queue.checkpoint(lease, "save", {"dataset": "x"}, now=2)
        completed = self.queue.complete(lease, {"dataset": "x"}, now=3)
        self.assertEqual(completed.state, "succeeded")
        self.assertEqual(completed.result, {"dataset": "x"})
        self.assertEqual(
            self.queue.enqueue(
                self.plan,
                "one",
                now=20,
                retry_policy=RetryPolicy(base_delay=0, max_delay=0),
            ),
            completed,
        )

    def test_cancellation_revokes_live_lease_immediately(self):
        lease = self.claim()
        self.queue.cancel(self.job.id, now=1)
        with self.assertRaises(LeaseError):
            self.queue.checkpoint(lease, "read", {}, now=2)
        with self.assertRaises(LeaseError):
            self.queue.complete(lease, {}, now=2)
        self.assertIsNone(self.queue.get(self.job.id).result)

    def test_backward_worker_clock_cannot_extend_a_lease(self):
        lease = self.claim()
        self.queue.heartbeat(lease, now=5)
        with self.assertRaises(LeaseError):
            self.queue.checkpoint(lease, "read", {}, now=4)

    def test_invalid_duration_worker_and_result_are_rejected(self):
        for duration in (0, -1, True, 3601, float("inf")):
            with self.assertRaises(ValidationError):
                self.queue.claim("worker", now=0, lease_seconds=duration)
        with self.assertRaises(ValidationError):
            self.queue.claim("bad worker", now=0)
        lease = self.claim()
        for result in ([], {"value": float("inf")}, {"value": "x" * 300_000}):
            with self.assertRaises(ValidationError):
                self.queue.checkpoint(lease, "read", result, now=1)
