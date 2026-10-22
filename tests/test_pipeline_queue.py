"""Queue admission and inspection survive restarts and preserve request identity."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import (
    ConflictError,
    IntegrityError,
    NotFoundError,
    ValidationError,
)
from batchledger.pipeline import JobQueue, PipelinePlan, RetryPolicy
from batchledger.storage.database import Database


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "catalog.sqlite3"
        self.database = Database(self.path)
        self.addCleanup(self.database.close)
        self.queue = JobQueue(self.database, clock=lambda: 10.0)
        self.plan = PipelinePlan.from_dict(
            {"version": 1, "steps": [{"id": "a", "kind": "noop"}]}
        )

    def test_enqueue_returns_persistent_pending_job(self):
        job = self.queue.enqueue(self.plan, "request-1")
        self.assertEqual(job.state, "pending")
        self.assertEqual(job.attempts, 0)
        self.assertEqual(job.created_at, 10)
        self.assertEqual(self.queue.get(job.id), job)

    def test_identical_request_reuses_job_without_extra_event(self):
        first = self.queue.enqueue(self.plan, "request")
        second = self.queue.enqueue(self.plan, "request", now=20)
        self.assertEqual(first, second)
        self.assertEqual(len(self.queue.events(first.id)), 1)

    def test_conflicting_plan_or_retry_policy_cannot_reuse_key(self):
        self.queue.enqueue(self.plan, "request")
        changed = self.plan.to_dict()
        changed["steps"][0]["config"] = {"version": 2}
        with self.assertRaises(ConflictError):
            self.queue.enqueue(changed, "request")
        with self.assertRaises(ConflictError):
            self.queue.enqueue(
                self.plan, "request", retry_policy=RetryPolicy(max_attempts=2)
            )

    def test_distinct_keys_allow_distinct_jobs_for_same_plan(self):
        self.assertNotEqual(
            self.queue.enqueue(self.plan, "one").id,
            self.queue.enqueue(self.plan, "two").id,
        )

    def test_reopen_preserves_schema_jobs_and_events(self):
        job = self.queue.enqueue(self.plan, "request")
        self.database.close()
        with Database(self.path) as reopened:
            queue = JobQueue(reopened)
            self.assertEqual(queue.get(job.id), job)
            self.assertEqual(queue.events(job.id)[0].kind, "enqueued")

    def test_pipeline_has_independent_version_table(self):
        self.assertEqual(
            self.database.connection.execute(
                "SELECT version FROM pipeline_schema WHERE name='jobs'"
            ).fetchone()[0],
            1,
        )
        self.database.connection.execute("UPDATE pipeline_schema SET version=99")
        with self.assertRaises(IntegrityError):
            JobQueue(self.database)

    def test_list_filter_and_limit(self):
        first = self.queue.enqueue(self.plan, "one", now=1)
        second = self.queue.enqueue(self.plan, "two", now=2)
        self.queue.cancel(first.id, now=3)
        self.assertEqual(
            [job.id for job in self.queue.list(state="pending")], [second.id]
        )
        self.assertEqual(len(self.queue.list(limit=1)), 1)
        for options in ({"state": "unknown"}, {"limit": 0}, {"limit": True}):
            with self.assertRaises(ValidationError):
                self.queue.list(**options)

    def test_events_cursor_has_stable_order(self):
        job = self.queue.enqueue(self.plan, "one")
        first = self.queue.events(job.id)[0]
        self.queue.cancel(job.id, now=11)
        remaining = self.queue.events(job.id, after=first.id)
        self.assertEqual([event.kind for event in remaining], ["cancelled"])
        self.assertEqual(remaining[0].to_dict()["details"], {})

    def test_missing_ids_are_never_empty_successes(self):
        for action in (
            self.queue.get,
            self.queue.cancel,
            self.queue.retry,
            self.queue.checkpoints,
            self.queue.events,
        ):
            with self.subTest(action=action.__name__), self.assertRaises(NotFoundError):
                action("missing")

    def test_cancel_is_idempotent_and_preserves_plan(self):
        job = self.queue.enqueue(self.plan, "one")
        cancelled = self.queue.cancel(job.id, now=11)
        self.assertEqual(cancelled.state, "cancelled")
        self.assertEqual(cancelled.plan, self.plan)
        self.assertEqual(self.queue.cancel(job.id, now=12), cancelled)
        self.assertEqual(len(self.queue.events(job.id)), 2)

    def test_pending_job_cannot_be_retried_as_dead(self):
        job = self.queue.enqueue(self.plan, "one")
        with self.assertRaises(ConflictError):
            self.queue.retry(job.id)

    def test_request_key_validation(self):
        for key in ("", "x" * 129, "bad\nkey", None, 1):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                self.queue.enqueue(self.plan, key)

    def test_event_cursor_validation(self):
        job = self.queue.enqueue(self.plan, "one")
        for cursor in (-1, True, None):
            with self.assertRaises(ValidationError):
                self.queue.events(job.id, after=cursor)

    def test_checkpoints_are_initially_empty(self):
        job = self.queue.enqueue(self.plan, "one")
        self.assertEqual(self.queue.checkpoints(job.id), {})
