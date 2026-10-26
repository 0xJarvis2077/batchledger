"""Recovery previews show bounded policy decisions without changing queue state."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.pipeline import JobQueue, RetryPolicy
from batchledger.pipeline.inspection import preview_recovery
from batchledger.storage import Catalog, Workspace


class RecoveryPreviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.database = self.catalog.database
        self.plan = {
            "version": 1,
            "steps": [
                {
                    "id": "work",
                    "kind": "unregistered",
                    "config": {"path": str(self.workspace / "missing-source.csv")},
                }
            ],
        }

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(["--workspace", str(self.workspace), *arguments])
        if code:
            self.assertEqual(output.getvalue(), "")
        else:
            self.assertEqual(errors.getvalue(), "")
        return code, json.loads(output.getvalue() or errors.getvalue())

    def abandon(self, queue, key, *, duration=10, policy=None):
        job = queue.enqueue(
            self.plan,
            key,
            now=0,
            retry_policy=policy or RetryPolicy(base_delay=2),
        )
        lease = queue.claim("abandoned", now=0, lease_seconds=duration)
        self.assertEqual(lease.job_id, job.id)
        return job, lease

    def snapshot(self):
        return list(self.database.connection.iterdump())

    def test_unused_workspace_stays_without_queue_tables_in_api_and_cli(self):
        before = self.snapshot()
        expected = {"observed_at": 10.0, "jobs": [], "has_more": False}
        self.assertEqual(preview_recovery(self.database, now=10), expected)
        with patch("batchledger.pipeline.inspection.time.time", return_value=10):
            self.assertEqual(self.invoke("recover-jobs", "--dry-run"), (0, expected))
        self.assertEqual(self.snapshot(), before)

    def test_empty_installed_queue_has_same_preview(self):
        empty = preview_recovery(self.database, now=10)
        JobQueue(self.database)
        self.assertEqual(preview_recovery(self.database, now=10), empty)

    def test_predicted_pending_and_dead_match_actual_recovery(self):
        queue = JobQueue(self.database)
        pending, lease = self.abandon(queue, "pending")
        queue.checkpoint(lease, "work", {"artifact": "saved"}, now=1)
        dead, _ = self.abandon(
            queue, "dead", policy=RetryPolicy(max_attempts=1, base_delay=2)
        )
        before = self.snapshot()
        result = preview_recovery(self.database, now=10)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result["observed_at"], 10)
        self.assertFalse(result["has_more"])
        predictions = {item["id"]: item for item in result["jobs"]}
        self.assertEqual(predictions[pending.id]["next_state"], "pending")
        self.assertEqual(predictions[pending.id]["available_at"], 12)
        self.assertEqual(predictions[dead.id]["next_state"], "dead")
        self.assertEqual(predictions[dead.id]["available_at"], 10)
        self.assertEqual(queue.recover(now=10), 2)
        for job_id, prediction in predictions.items():
            actual = queue.get(job_id)
            self.assertEqual(actual.state, prediction["next_state"])
            self.assertEqual(actual.available_at, prediction["available_at"])
            self.assertEqual(actual.attempts, prediction["attempts"])
            self.assertEqual(actual.generation, prediction["generation"])
        self.assertEqual(queue.checkpoints(pending.id), {"work": {"artifact": "saved"}})

    def test_later_attempt_uses_capped_exponential_delay(self):
        queue = JobQueue(self.database)
        job, lease = self.abandon(
            queue,
            "again",
            duration=1,
            policy=RetryPolicy(max_attempts=4, base_delay=2, max_delay=3),
        )
        queue.fail(lease, "temporary", now=0)
        queue.claim("second", now=2, lease_seconds=1)
        row = preview_recovery(self.database, now=3)["jobs"][0]
        self.assertEqual((row["attempts"], row["generation"]), (2, 2))
        self.assertEqual(row["available_at"], 6)
        queue.recover(now=3)
        self.assertEqual(queue.get(job.id).available_at, 6)

    def test_only_expired_running_jobs_are_included_at_exact_deadline(self):
        queue = JobQueue(self.database)
        _, lease = self.abandon(queue, "dead")
        queue.fail(lease, "permanent", now=0, retryable=False)
        _, lease = self.abandon(queue, "done")
        queue.checkpoint(lease, "work", {}, now=0)
        queue.complete(lease, {}, now=0)
        cancelled = queue.enqueue(self.plan, "cancelled", now=0)
        queue.cancel(cancelled.id, now=0)
        expired, _ = self.abandon(queue, "expired", duration=10)
        self.abandon(queue, "live", duration=20)
        queue.enqueue(self.plan, "pending", now=0)
        before = self.snapshot()
        self.assertEqual(preview_recovery(self.database, now=9)["jobs"], [])
        result = preview_recovery(self.database, now=10)
        self.assertEqual([item["id"] for item in result["jobs"]], [expired.id])
        self.assertEqual(self.snapshot(), before)

    def test_candidates_are_ordered_by_expiry_then_id_with_exact_lookahead(self):
        queue = JobQueue(self.database)
        jobs = [
            self.abandon(queue, "later", duration=3)[0],
            self.abandon(queue, "tie-first", duration=1)[0],
            self.abandon(queue, "tie-second", duration=1)[0],
        ]
        expected = sorted(job.id for job in jobs[1:]) + [jobs[0].id]
        before = self.snapshot()
        for limit in (1, 2, 3, 4):
            with self.subTest(limit=limit):
                result = preview_recovery(self.database, now=3, limit=limit)
                self.assertEqual(
                    [item["id"] for item in result["jobs"]], expected[:limit]
                )
                self.assertEqual(result["has_more"], limit < len(expected))
        self.assertEqual(self.snapshot(), before)

    def test_maximum_limit_keeps_lookahead_internal(self):
        queue = JobQueue(self.database)
        for index in range(1001):
            self.abandon(queue, str(index), duration=1)
        result = preview_recovery(self.database, now=1, limit=1000)
        self.assertEqual(len(result["jobs"]), 1000)
        self.assertTrue(result["has_more"])
        self.assertEqual(queue.recover(now=1, limit=1000), 1000)
        remaining = preview_recovery(self.database, now=1, limit=1000)
        self.assertEqual(len(remaining["jobs"]), 1)
        self.assertFalse(remaining["has_more"])

    def test_inspection_works_with_sqlite_writes_disabled(self):
        queue = JobQueue(self.database)
        job, _ = self.abandon(queue, "read-only")
        before = self.snapshot()
        changes = self.database.connection.total_changes
        self.database.connection.execute("PRAGMA query_only=ON")
        try:
            result = preview_recovery(self.database, now=10)
        finally:
            self.database.connection.execute("PRAGMA query_only=OFF")
        self.assertEqual(result["jobs"][0]["id"], job.id)
        self.assertEqual(self.database.connection.total_changes, changes)
        self.assertEqual(self.snapshot(), before)

    def test_clock_is_observed_once_and_invalid_inputs_never_create_queue(self):
        before = self.snapshot()
        with patch(
            "batchledger.pipeline.inspection.time.time", side_effect=[10, 999]
        ) as clock:
            self.assertEqual(preview_recovery(self.database)["observed_at"], 10)
        clock.assert_called_once_with()
        for now in (True, -1, "1", float("nan"), float("inf")):
            with self.subTest(now=now), self.assertRaises(ValidationError):
                preview_recovery(self.database, now=now)
        for limit in (True, 0, -1, 1001, "1", None):
            with self.subTest(limit=limit), self.assertRaises(ValidationError):
                preview_recovery(self.database, now=10, limit=limit)
        self.assertEqual(self.snapshot(), before)

    def test_unsupported_or_missing_queue_version_is_an_integrity_error(self):
        JobQueue(self.database)
        for statement in (
            "UPDATE pipeline_schema SET version=99",
            "DELETE FROM pipeline_schema",
        ):
            self.database.connection.execute(statement)
            before = self.snapshot()
            with self.assertRaises(IntegrityError):
                preview_recovery(self.database, now=10)
            self.assertEqual(self.snapshot(), before)

    def test_cli_preview_neither_constructs_queue_nor_invokes_handlers(self):
        queue = JobQueue(self.database)
        job, lease = self.abandon(queue, "no-processors")
        before = self.snapshot()
        with (
            patch("batchledger.commands.pipeline.JobQueue", side_effect=AssertionError),
            patch(
                "batchledger.commands.pipeline.builtin_handlers",
                side_effect=AssertionError,
            ),
            patch("batchledger.pipeline.inspection.time.time", return_value=10),
        ):
            code, result = self.invoke("recover-jobs", "--dry-run", "--limit", "1")
        self.assertEqual(code, 0)
        self.assertEqual(result["jobs"][0]["id"], job.id)
        self.assertEqual(result["jobs"][0]["next_state"], "pending")
        self.assertEqual(
            set(result["jobs"][0]),
            {
                "id",
                "generation",
                "attempts",
                "max_attempts",
                "lease_until",
                "next_state",
                "available_at",
            },
        )
        self.assertNotIn(lease.token, json.dumps(result))
        self.assertEqual(self.snapshot(), before)

    def test_cli_invalid_limits_do_not_install_queue(self):
        before = self.snapshot()
        for limit in ("0", "-1", "1001"):
            with self.subTest(limit=limit):
                code, result = self.invoke(
                    "recover-jobs", "--dry-run", "--limit", limit
                )
                self.assertEqual(code, 2)
                self.assertEqual(result["error"], "validation_error")
        self.assertEqual(self.snapshot(), before)

    def test_preview_does_not_reserve_job_against_another_worker(self):
        queue = JobQueue(self.database)
        job, _ = self.abandon(queue, "takeover", policy=RetryPolicy(base_delay=0))
        forecast = preview_recovery(self.database, now=10)["jobs"][0]
        self.assertEqual(forecast["generation"], 1)
        with Catalog(self.workspace) as other:
            replacement = JobQueue(other.database).claim(
                "replacement", now=10, lease_seconds=30
            )
        self.assertEqual(replacement.job_id, job.id)
        self.assertEqual(replacement.generation, 2)
        self.assertEqual(queue.recover(now=10), 0)
        self.assertEqual(queue.get(job.id).state, "running")
        self.assertEqual(preview_recovery(self.database, now=10)["jobs"], [])

    def test_cancellation_after_preview_remains_cancelled(self):
        queue = JobQueue(self.database)
        job, _ = self.abandon(queue, "cancel-after-preview")
        self.assertEqual(len(preview_recovery(self.database, now=10)["jobs"]), 1)
        with Catalog(self.workspace) as other:
            JobQueue(other.database).cancel(job.id, now=10)
        self.assertEqual(queue.recover(now=10), 0)
        self.assertEqual(queue.get(job.id).state, "cancelled")

    def test_corrupt_persisted_policies_are_integrity_errors_in_api_and_cli(self):
        queue = JobQueue(self.database)
        job, _ = self.abandon(queue, "broken-policy")
        for encoded in (
            "{",
            "[]",
            b"{}",
            '{"max_attempts":0}',
            '{"base_delay":"invalid"}',
            '{"max_delay":0}',
            '{"unexpected":1}',
        ):
            with self.subTest(encoded=encoded):
                self.database.connection.execute(
                    "UPDATE pipeline_jobs SET policy_json=? WHERE id=?",
                    (encoded, job.id),
                )
                before = self.snapshot()
                with self.assertRaises(IntegrityError):
                    preview_recovery(self.database, now=10)
                with patch(
                    "batchledger.pipeline.inspection.time.time", return_value=10
                ):
                    code, result = self.invoke("recover-jobs", "--dry-run")
                self.assertEqual(code, 5)
                self.assertEqual(result["error"], "integrity_error")
                self.assertEqual(self.snapshot(), before)

    def test_missing_queue_jobs_table_is_a_read_only_integrity_failure(self):
        JobQueue(self.database)
        self.database.connection.execute("DROP TABLE pipeline_jobs")
        before = self.snapshot()
        with self.assertRaises(IntegrityError):
            preview_recovery(self.database, now=10)
        code, result = self.invoke("recover-jobs", "--dry-run")
        self.assertEqual(code, 5)
        self.assertEqual(result["error"], "integrity_error")
        self.assertEqual(self.snapshot(), before)

    def test_missing_queue_version_column_is_an_integrity_error(self):
        JobQueue(self.database)
        self.database.connection.execute(
            "ALTER TABLE pipeline_schema RENAME COLUMN version TO unavailable"
        )
        before = self.snapshot()
        with self.assertRaises(IntegrityError):
            preview_recovery(self.database, now=10)
        code, result = self.invoke("recover-jobs", "--dry-run")
        self.assertEqual(code, 5)
        self.assertEqual(result["error"], "integrity_error")
        self.assertEqual(self.snapshot(), before)

    def test_busy_database_stays_a_conflict_and_programming_errors_propagate(self):
        locked = sqlite3.OperationalError("database is locked")
        locked.sqlite_errorcode = sqlite3.SQLITE_BUSY
        syntax = sqlite3.OperationalError('near "SELECT": syntax error')
        syntax.sqlite_errorcode = sqlite3.SQLITE_ERROR
        for error, expected in (
            (locked, ConflictError),
            (syntax, sqlite3.OperationalError),
            (TypeError("programming failure"), TypeError),
        ):
            with (
                self.subTest(error=error),
                patch(
                    "batchledger.pipeline.inspection._queue_installed",
                    side_effect=error,
                ),
            ):
                with self.assertRaises(expected):
                    preview_recovery(self.database, now=10)


class RetryDecisionTests(unittest.TestCase):
    def test_deadline_policy_is_shared_for_retry_and_terminal_failure(self):
        policy = RetryPolicy(max_attempts=3, base_delay=2, max_delay=3)
        self.assertEqual(policy.next_available_at(1, now=10), 12)
        self.assertEqual(policy.next_available_at(2, now=10), 13)
        self.assertIsNone(policy.next_available_at(3, now=10))
        self.assertIsNone(policy.next_available_at(1, now=10, retryable=False))
        self.assertEqual(RetryPolicy(base_delay=0).next_available_at(1, now=10), 10)

    def test_deadline_policy_validates_attempt_clock_and_retryability(self):
        policy = RetryPolicy()
        for attempt in (True, 0, -1, 101):
            with self.subTest(attempt=attempt), self.assertRaises(ValidationError):
                policy.next_available_at(attempt, now=10)
        for now in (True, -1, float("nan"), float("inf")):
            with self.subTest(now=now), self.assertRaises(ValidationError):
                policy.next_available_at(1, now=now)
        with self.assertRaises(ValidationError):
            policy.next_available_at(1, now=10, retryable=1)
        with self.assertRaises(ValidationError):
            RetryPolicy(base_delay=1e308, max_delay=1e308).next_available_at(
                1, now=1e308
            )
