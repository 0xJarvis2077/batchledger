"""Verify durable queue evidence without installing or executing a queue."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main, parser
from batchledger.codec import canonical_json, parse_json
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.pipeline import JobQueue, RetryPolicy
from batchledger.pipeline.health import verify_queue
from batchledger.pipeline.state import record_event
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace


PLAN = {
    "version": 1,
    "steps": [
        {"id": "read", "kind": "custom"},
        {"id": "save", "kind": "custom", "depends_on": ["read"]},
    ],
}


class QueueIntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.database = self.catalog.database
        self.connection = self.database.connection

    def enqueue(self, *, max_attempts=3):
        self.queue = JobQueue(self.database)
        self.job = self.queue.enqueue(
            PLAN,
            "request",
            now=10,
            retry_policy=RetryPolicy(max_attempts=max_attempts, base_delay=0),
        )
        return self.job

    def complete(self):
        self.enqueue()
        lease = self.queue.claim("worker", now=10, lease_seconds=30)
        self.queue.checkpoint(lease, "read", {"arbitrary": [1, "合成"]}, now=11)
        self.queue.checkpoint(lease, "save", {"written": True}, now=12)
        self.queue.complete(lease, {"custom_summary": "done"}, now=13)
        return lease

    def assert_invalid_job_value(self, column, values):
        old = self.connection.execute(
            f"SELECT {column} FROM pipeline_jobs WHERE id=?", (self.job.id,)
        ).fetchone()[0]
        for value in values:
            with self.subTest(column=column, value_type=type(value).__name__):
                self.connection.execute(
                    f"UPDATE pipeline_jobs SET {column}=? WHERE id=?",
                    (value, self.job.id),
                )
                try:
                    with self.assertRaises(IntegrityError):
                        verify_queue(self.database)
                finally:
                    self.connection.execute(
                        f"UPDATE pipeline_jobs SET {column}=? WHERE id=?",
                        (old, self.job.id),
                    )

    def test_absent_queue_is_not_installed_or_written(self):
        before = list(self.connection.iterdump())
        changes = self.connection.total_changes
        with patch(
            "batchledger.pipeline.queue.JobQueue.__init__",
            side_effect=AssertionError("verification must not install a queue"),
        ):
            self.assertEqual(
                verify_queue(self.database),
                {
                    "verified": True,
                    "installed": False,
                    "schema_version": None,
                    "jobs": 0,
                    "checkpoints": 0,
                    "events": 0,
                },
            )
        self.assertEqual(list(self.connection.iterdump()), before)
        self.assertEqual(self.connection.total_changes, changes)

    def test_empty_installed_queue_is_valid(self):
        JobQueue(self.database)
        self.assertEqual(
            verify_queue(self.database),
            {
                "verified": True,
                "installed": True,
                "schema_version": 1,
                "jobs": 0,
                "checkpoints": 0,
                "events": 0,
            },
        )

    def test_real_read_lock_is_a_retryable_conflict_and_leaves_evidence_unchanged(self):
        self.enqueue()
        before = list(self.connection.iterdump())
        changes = self.connection.total_changes
        self.connection.execute("PRAGMA busy_timeout=0")
        self.connection.execute("PRAGMA journal_mode=DELETE")
        writer = sqlite3.connect(self.database.path, isolation_level=None, timeout=0)
        try:
            writer.execute("BEGIN EXCLUSIVE")
            with self.assertRaisesRegex(ConflictError, "retry later") as raised:
                verify_queue(self.database)
            self.assertEqual(
                raised.exception.__cause__.sqlite_errorcode, sqlite3.SQLITE_BUSY
            )
            self.assertFalse(self.connection.in_transaction)
        finally:
            writer.rollback()
            writer.close()
        self.assertTrue(verify_queue(self.database)["verified"])
        self.assertEqual(self.connection.total_changes, changes)
        self.assertEqual(list(self.connection.iterdump()), before)

    def test_locked_and_extended_busy_codes_remain_conflicts(self):
        for code in (sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY | (2 << 8)):
            error = sqlite3.OperationalError("temporary lock")
            error.sqlite_errorcode = code
            with (
                self.subTest(code=code),
                patch("batchledger.pipeline.health._schema", side_effect=error),
            ):
                with self.assertRaises(ConflictError):
                    verify_queue(self.database)

    def test_completed_custom_results_are_valid_without_runner_specific_shape(self):
        self.complete()
        report = verify_queue(self.database)
        self.assertEqual(
            report,
            {
                "verified": True,
                "installed": True,
                "schema_version": 1,
                "jobs": 1,
                "checkpoints": 2,
                "events": 5,
            },
        )
        self.assertNotIn("合成", canonical_json(report))
        self.assertNotIn("request", canonical_json(report))

    def test_cancelled_and_expired_running_jobs_are_checked_without_recovery(self):
        first = self.enqueue()
        self.queue.cancel(first.id, now=11)
        running = self.queue.enqueue(PLAN, "running", now=0)
        self.queue.claim("old-worker", now=1, lease_seconds=1)
        before = list(self.connection.iterdump())
        report = verify_queue(self.database)
        self.assertEqual(report["jobs"], 2)
        self.assertEqual(self.queue.get(running.id).state, "running")
        self.assertEqual(list(self.connection.iterdump()), before)

    def test_retry_keeps_old_checkpoints_and_explicit_clocks_need_not_be_monotonic(
        self,
    ):
        self.enqueue(max_attempts=1)
        old = self.queue.claim("old", now=10, lease_seconds=30)
        self.queue.checkpoint(old, "read", {"old": True}, now=11)
        self.queue.fail(old, "failed", now=12)
        pending = self.queue.retry(self.job.id, now=2)
        self.assertEqual(pending.attempts, 0)
        self.assertGreater(pending.generation, old.generation)
        self.assertTrue(verify_queue(self.database)["verified"])
        new = self.queue.claim("new", now=2, lease_seconds=30)
        self.queue.checkpoint(new, "save", {}, now=3)
        self.queue.complete(new, {"done": True}, now=4)
        self.assertTrue(verify_queue(self.database)["verified"])

    def test_missing_queue_table_is_rejected_without_repair(self):
        self.enqueue()
        self.connection.execute("DROP TABLE pipeline_events")
        before = list(self.connection.iterdump())
        with self.assertRaisesRegex(IntegrityError, "incomplete"):
            verify_queue(self.database)
        self.assertEqual(list(self.connection.iterdump()), before)

    def test_view_with_queue_table_name_is_not_an_absent_queue(self):
        self.connection.execute("CREATE VIEW pipeline_jobs AS SELECT 1 AS id")
        with self.assertRaises(IntegrityError):
            verify_queue(self.database)

    def test_unknown_or_missing_queue_version_is_rejected(self):
        self.enqueue()
        self.connection.execute("UPDATE pipeline_schema SET version=2")
        with self.assertRaisesRegex(IntegrityError, "version"):
            verify_queue(self.database)
        self.connection.execute("DELETE FROM pipeline_schema")
        with self.assertRaisesRegex(IntegrityError, "version"):
            verify_queue(self.database)

    def test_incompatible_columns_are_rejected(self):
        JobQueue(self.database)
        self.connection.execute("DROP TABLE pipeline_events")
        self.connection.execute("CREATE TABLE pipeline_events (id INTEGER PRIMARY KEY)")
        with self.assertRaisesRegex(IntegrityError, "structure"):
            verify_queue(self.database)

    def test_optional_listing_indexes_are_neither_required_nor_recreated(self):
        self.enqueue()
        self.connection.execute("DROP INDEX pipeline_created")
        self.connection.execute("DROP INDEX pipeline_state_created")
        before = list(self.connection.iterdump())
        self.assertTrue(verify_queue(self.database)["verified"])
        self.assertEqual(list(self.connection.iterdump()), before)

    def test_bad_plan_json_and_request_hash_are_detected(self):
        self.enqueue()
        self.assert_invalid_job_value(
            "plan_json", ["[", "[]", "{}", '{"version":1,"version":1}']
        )
        self.assert_invalid_job_value("request_hash", ["0" * 64, "wrong"])

    def test_policy_shape_semantics_and_hash_binding_are_detected(self):
        self.enqueue()
        self.assert_invalid_job_value(
            "policy_json",
            [
                "[",
                "[]",
                "{}",
                canonical_json({"max_attempts": 0, "base_delay": 0, "max_delay": 0}),
                canonical_json({"max_attempts": 3, "base_delay": 10, "max_delay": 1}),
                canonical_json({"max_attempts": 3, "base_delay": 1, "max_delay": 100}),
            ],
        )
        self.assert_invalid_job_value("max_attempts", [2, 4])

    def test_noncanonical_persisted_objects_are_detected(self):
        self.enqueue()
        original = self.connection.execute(
            "SELECT plan_json FROM pipeline_jobs"
        ).fetchone()[0]
        self.assert_invalid_job_value(
            "plan_json", [json.dumps(json.loads(original), indent=2)]
        )

    def test_oversized_plan_is_rejected_before_json_parsing(self):
        self.enqueue()
        self.connection.execute(
            "UPDATE pipeline_jobs SET plan_json=?", ("[" * 1_048_577,)
        )
        with patch(
            "batchledger.pipeline.health.parse_json",
            side_effect=AssertionError("oversized plan must not reach the JSON parser"),
        ):
            with self.assertRaisesRegex(IntegrityError, "byte limit"):
                verify_queue(self.database)

    def test_blob_json_is_rejected_as_invalid_persisted_text(self):
        self.enqueue()
        self.assert_invalid_job_value("plan_json", [b"{}"])

    def test_success_requires_a_bounded_object_result(self):
        self.complete()
        self.assert_invalid_job_value(
            "result_json", [None, "[", "[]", '{"x":"' + "x" * 262_144 + '"}']
        )

    def test_unfinished_job_cannot_have_a_final_result(self):
        self.enqueue()
        self.assert_invalid_job_value("result_json", ["{}"])

    def test_state_attempts_times_and_inactive_lease_fields_are_checked(self):
        self.enqueue()
        self.connection.execute("PRAGMA ignore_check_constraints=ON")
        try:
            self.assert_invalid_job_value("state", ["unknown"])
            self.assert_invalid_job_value("attempts", [-1, 4])
            self.assert_invalid_job_value("generation", [-1])
            self.assert_invalid_job_value("available_at", [-1, float("inf")])
            self.assert_invalid_job_value("worker", ["unexpected-worker"])
            self.assert_invalid_job_value("last_error", ["", "x" * 2001])
        finally:
            self.connection.execute("PRAGMA ignore_check_constraints=OFF")

    def test_running_job_requires_lease_credentials_and_claimed_attempt(self):
        self.enqueue()
        self.queue.claim("worker", now=10, lease_seconds=30)
        self.assert_invalid_job_value("worker", ["bad worker"])
        self.assert_invalid_job_value("lease_token", ["bad-token"])
        self.assert_invalid_job_value("lease_until", [-1])
        self.assert_invalid_job_value("attempts", [0])
        self.assert_invalid_job_value("generation", [0])

    def test_invalid_job_id_and_request_key_are_detected(self):
        self.enqueue()
        self.assert_invalid_job_value("idempotency_key", ["", "x" * 129, "bad\nkey"])
        self.connection.execute("DELETE FROM pipeline_events")
        self.connection.execute("UPDATE pipeline_jobs SET id='invalid'")
        with self.assertRaisesRegex(IntegrityError, "job ID"):
            verify_queue(self.database)

    def test_checkpoint_requires_known_step_dependencies_and_valid_generation(self):
        self.complete()
        self.connection.execute(
            "UPDATE pipeline_checkpoints SET step_id='unknown' WHERE step_id='save'"
        )
        with self.assertRaises(IntegrityError):
            verify_queue(self.database)
        self.connection.execute(
            "UPDATE pipeline_checkpoints SET step_id='save' WHERE step_id='unknown'"
        )
        for generation in (0, 2):
            self.connection.execute(
                "UPDATE pipeline_checkpoints SET generation=? WHERE step_id='read'",
                (generation,),
            )
            with self.assertRaises(IntegrityError):
                verify_queue(self.database)
        self.connection.execute("UPDATE pipeline_checkpoints SET generation=1")
        self.connection.execute("DELETE FROM pipeline_checkpoints WHERE step_id='read'")
        with self.assertRaisesRegex(IntegrityError, "dependencies"):
            verify_queue(self.database)

    def test_successful_job_requires_all_plan_checkpoints(self):
        self.complete()
        self.connection.execute("DELETE FROM pipeline_checkpoints WHERE step_id='save'")
        with self.assertRaisesRegex(IntegrityError, "missing checkpoints"):
            verify_queue(self.database)

    def test_invalid_checkpoint_json_is_detected_without_echoing_content(self):
        self.complete()
        for value in ('{"secret":"DO_NOT_ECHO"', "[]", '{"x":"' + "x" * 262_144 + '"}'):
            self.connection.execute(
                "UPDATE pipeline_checkpoints SET result_json=? WHERE step_id='read'",
                (value,),
            )
            with self.assertRaises(IntegrityError) as raised:
                verify_queue(self.database)
            self.assertNotIn("DO_NOT_ECHO", str(raised.exception))

    def test_event_objects_are_validated_and_budget_is_adjustable(self):
        self.enqueue()
        original = self.connection.execute(
            "SELECT details_json FROM pipeline_events"
        ).fetchone()[0]
        for value in ("[", "[]", '{ "noncanonical": true }'):
            self.connection.execute(
                "UPDATE pipeline_events SET details_json=?", (value,)
            )
            with self.assertRaises(IntegrityError):
                verify_queue(self.database)
        self.connection.execute(
            "UPDATE pipeline_events SET details_json=?", (original,)
        )
        record_event(
            self.connection, self.job.id, "custom", 1, {"large": "x" * 1_048_576}
        )
        with self.assertRaisesRegex(IntegrityError, "max_event_bytes"):
            verify_queue(self.database)
        self.assertEqual(
            verify_queue(self.database, max_event_bytes=2_097_152)["events"], 2
        )

    def test_deep_historical_event_keeps_writer_contract(self):
        self.enqueue()
        value = {}
        for _ in range(80):
            value = {"nested": value}
        record_event(self.connection, self.job.id, "custom", 0, value)
        self.assertEqual(verify_queue(self.database)["events"], 2)

    def test_invalid_event_text_is_a_domain_error_without_echoing_bytes(self):
        self.enqueue()
        self.connection.execute("UPDATE pipeline_events SET kind=?", (b"bad-kind",))
        with self.assertRaises(IntegrityError):
            verify_queue(self.database)
        self.connection.execute("UPDATE pipeline_events SET kind='enqueued'")
        self.connection.execute(
            "UPDATE pipeline_events SET details_json=CAST(X'80' AS TEXT)"
        )
        with self.assertRaisesRegex(IntegrityError, "cannot be read"):
            verify_queue(self.database)

    def test_all_counts_share_one_snapshot_during_concurrent_enqueue(self):
        self.enqueue()
        with Catalog(self.workspace) as writer:
            queue = JobQueue(writer.database)
            published, failures = [], []

            def enqueue_before_events(statement):
                if (
                    "SELECT id, kind, at FROM pipeline_events" in statement
                    and not published
                ):
                    published.append(True)
                    try:
                        queue.enqueue(PLAN, "concurrent", now=0)
                    except Exception as exc:
                        failures.append(exc)

            self.connection.set_trace_callback(enqueue_before_events)
            try:
                report = verify_queue(self.database)
            finally:
                self.connection.set_trace_callback(None)
        self.assertEqual((published, failures), ([True], []))
        self.assertEqual((report["jobs"], report["events"]), (1, 1))
        later = verify_queue(self.database)
        self.assertEqual((later["jobs"], later["events"]), (2, 2))

    def test_policy_budget_can_be_raised_and_invalid_budgets_are_validation_errors(
        self,
    ):
        self.enqueue()
        with self.assertRaisesRegex(IntegrityError, "max_policy_bytes"):
            verify_queue(self.database, max_policy_bytes=1)
        self.assertTrue(verify_queue(self.database, max_policy_bytes=4096)["verified"])
        for option in ("max_policy_bytes", "max_event_bytes"):
            for value in (0, -1, True, 1.0, None, 2**63):
                with (
                    self.subTest(option=option, value=value),
                    self.assertRaises(ValidationError),
                ):
                    verify_queue(self.database, **{option: value})

    def test_foreign_key_orphans_are_rejected(self):
        self.enqueue()
        self.connection.execute("PRAGMA foreign_keys=OFF")
        self.connection.execute(
            "INSERT INTO pipeline_events(job_id,kind,at,details_json) VALUES (?,?,?,?)",
            ("0" * 32, "custom", 1, "{}"),
        )
        with self.assertRaisesRegex(IntegrityError, "missing jobs"):
            verify_queue(self.database)

    def test_verification_succeeds_with_all_catalog_writes_denied(self):
        self.complete()
        before = list(self.connection.iterdump())
        changes = self.connection.total_changes
        forbidden = {
            sqlite3.SQLITE_INSERT,
            sqlite3.SQLITE_UPDATE,
            sqlite3.SQLITE_DELETE,
            sqlite3.SQLITE_CREATE_TABLE,
            sqlite3.SQLITE_DROP_TABLE,
            sqlite3.SQLITE_CREATE_INDEX,
            sqlite3.SQLITE_DROP_INDEX,
            sqlite3.SQLITE_ALTER_TABLE,
            sqlite3.SQLITE_ATTACH,
            sqlite3.SQLITE_DETACH,
        }
        attempted = []

        def authorize(action, first, second, database, trigger):
            if action in forbidden:
                attempted.append(action)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.connection.set_authorizer(authorize)
        try:
            self.assertTrue(verify_queue(self.database)["verified"])
        finally:
            self.connection.set_authorizer(None)
        self.assertEqual(attempted, [])
        self.assertEqual(self.connection.total_changes, changes)
        self.assertEqual(list(self.connection.iterdump()), before)

    def test_oversized_events_are_not_passed_to_parser(self):
        self.enqueue()
        huge = canonical_json({"large": "x" * 5000})
        record_event(self.connection, self.job.id, "custom", 0, parse_json(huge))
        with patch(
            "batchledger.pipeline.health.parse_json", wraps=parse_json
        ) as parsed:
            with self.assertRaises(IntegrityError):
                verify_queue(self.database, max_event_bytes=4096)
        self.assertNotIn(huge, [call.args[0] for call in parsed.call_args_list])


class QueueIntegrityCommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "workspace"
        Workspace.initialize(self.workspace)

    def invoke(self, *arguments, workspace=None):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(
                [
                    "--workspace",
                    str(workspace or self.workspace),
                    "verify-queue",
                    *arguments,
                ]
            )
        return status, output.getvalue(), errors.getvalue()

    def test_absent_queue_stays_absent_and_cli_defaults_are_visible(self):
        args = parser().parse_args(["verify-queue"])
        self.assertEqual(
            (args.max_policy_bytes, args.max_event_bytes), (1_048_576, 1_048_576)
        )
        with Catalog(self.workspace) as catalog:
            before = list(catalog.database.connection.iterdump())
        status, output, errors = self.invoke()
        self.assertEqual((status, errors), (0, ""))
        self.assertFalse(json.loads(output)["installed"])
        with Catalog(self.workspace) as catalog:
            self.assertEqual(list(catalog.database.connection.iterdump()), before)

    def test_valid_and_tampered_jobs_use_stable_json_exit_codes(self):
        with Catalog(self.workspace) as catalog:
            JobQueue(catalog.database).enqueue(PLAN, "request", now=0)
        status, output, errors = self.invoke()
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(output)["jobs"], 1)
        with Catalog(self.workspace) as catalog:
            catalog.database.connection.execute(
                "UPDATE pipeline_jobs SET plan_json='['"
            )
        status, output, errors = self.invoke()
        self.assertEqual((status, output), (5, ""))
        self.assertEqual(json.loads(errors)["error"], "integrity_error")

    def test_cli_exposes_auxiliary_budgets_and_rejects_invalid_values(self):
        with Catalog(self.workspace) as catalog:
            JobQueue(catalog.database).enqueue(PLAN, "request", now=0)
        status, output, errors = self.invoke("--max-policy-bytes", "1")
        self.assertEqual((status, output), (5, ""))
        self.assertIn("max_policy_bytes", json.loads(errors)["message"])
        self.assertEqual(self.invoke("--max-policy-bytes", "4096")[0], 0)
        for option in ("--max-policy-bytes", "--max-event-bytes"):
            status, output, errors = self.invoke(option, "0")
            self.assertEqual((status, output), (2, ""))
            self.assertEqual(json.loads(errors)["error"], "validation_error")

    def test_missing_workspace_is_not_created(self):
        missing = self.workspace.parent / "absent"
        status, output, errors = self.invoke(workspace=missing)
        self.assertEqual((status, output), (3, ""))
        self.assertEqual(json.loads(errors)["error"], "not_found")
        self.assertFalse(missing.exists())

    def test_help_describes_read_only_verification(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            main(["verify-queue", "--help"])
        self.assertEqual(raised.exception.code, 0)
        for value in ("Read-only", "--max-event-bytes", "--max-policy-bytes"):
            self.assertIn(value, output.getvalue())
