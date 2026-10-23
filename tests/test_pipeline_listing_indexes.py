"""Old queues gain additive listing indexes and real list calls use ordered seeks."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import IntegrityError
from batchledger.pipeline import JobQueue
from batchledger.storage import Catalog, Workspace
from tools.benchmark_queue import benchmark


class ListingIndexTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        Workspace.initialize(self.root)
        self.catalog = Catalog(self.root)
        self.addCleanup(self.catalog.close)
        self.database = self.catalog.database
        self.queue = JobQueue(self.database)
        self.plan = {"version": 1, "steps": [{"id": "work", "kind": "noop"}]}

    def indexes(self):
        return {
            row["name"]
            for row in self.database.connection.execute(
                "PRAGMA index_list(pipeline_jobs)"
            )
        }

    def remove_listing_indexes(self):
        self.database.connection.execute("DROP INDEX IF EXISTS pipeline_created")
        self.database.connection.execute("DROP INDEX IF EXISTS pipeline_state_created")

    def test_new_queues_install_ordered_indexes_without_changing_schema_version(self):
        self.assertTrue(
            {"pipeline_created", "pipeline_state_created", "pipeline_ready"}
            <= self.indexes()
        )
        self.assertEqual(
            self.database.connection.execute(
                "SELECT version FROM pipeline_schema WHERE name='jobs'"
            ).fetchone()[0],
            1,
        )
        for index, columns in (
            ("pipeline_created", ["created_at", "id"]),
            ("pipeline_state_created", ["state", "created_at", "id"]),
        ):
            self.assertEqual(
                [
                    row["name"]
                    for row in self.database.connection.execute(
                        f"PRAGMA index_info({index})"
                    )
                ],
                columns,
            )

    def test_older_queue_upgrades_idempotently_without_changing_jobs_or_events(self):
        first = self.queue.enqueue(self.plan, "first", now=1)
        self.queue.enqueue(self.plan, "second", now=2)
        lease = self.queue.claim("worker", now=2)
        self.queue.checkpoint(lease, "work", {"artifact": "kept"}, now=3)
        self.remove_listing_indexes()
        before = {
            table: list(self.database.connection.execute("SELECT * FROM " + table))
            for table in (
                "pipeline_jobs",
                "pipeline_events",
                "pipeline_checkpoints",
                "pipeline_schema",
            )
        }
        for _ in range(2):
            upgraded = JobQueue(self.database)
            self.assertTrue(
                {"pipeline_created", "pipeline_state_created"} <= self.indexes()
            )
            for table, rows in before.items():
                self.assertEqual(
                    list(self.database.connection.execute("SELECT * FROM " + table)),
                    rows,
                )
            self.assertEqual(
                upgraded.checkpoints(first.id), {"work": {"artifact": "kept"}}
            )

    def test_unknown_schema_is_rejected_without_adding_indexes(self):
        self.remove_listing_indexes()
        self.database.connection.execute("UPDATE pipeline_schema SET version=99")
        with self.assertRaises(IntegrityError):
            JobQueue(self.database)
        self.assertFalse(
            {"pipeline_created", "pipeline_state_created"} & self.indexes()
        )

    def test_actual_paginated_queries_use_ordered_indexes_without_temporary_sort(self):
        jobs = [
            self.queue.enqueue(self.plan, str(index), now=index // 3)
            for index in range(18)
        ]
        for job in jobs[::3]:
            self.queue.cancel(job.id, now=10)
        for state in (None, "pending", "cancelled"):
            for after in (None, jobs[8].id):
                with self.subTest(state=state, after=after):
                    traced = []
                    self.database.connection.set_trace_callback(traced.append)
                    try:
                        actual = self.queue.list(state=state, after=after, limit=3)
                    finally:
                        self.database.connection.set_trace_callback(None)
                    query = next(
                        sql for sql in traced if "ORDER BY created_at,id" in sql
                    )
                    details = " ".join(
                        row[3]
                        for row in self.database.connection.execute(
                            "EXPLAIN QUERY PLAN " + query
                        )
                    )
                    expected_index = (
                        "pipeline_created"
                        if state is None
                        else "pipeline_state_created"
                    )
                    self.assertIn(expected_index, details)
                    self.assertNotIn("TEMP B-TREE", details)
                    if after is not None:
                        self.assertIn("SEARCH", details)
                    anchor = self.queue.get(after) if after else None
                    expected = [
                        job
                        for job in self.queue.list(limit=100)
                        if (state is None or job.state == state)
                        and (
                            anchor is None
                            or (job.created_at, job.id) > (anchor.created_at, anchor.id)
                        )
                    ]
                    self.assertEqual(actual, tuple(expected[:3]))

    def test_worker_claim_still_uses_its_separate_readiness_index(self):
        self.queue.enqueue(self.plan, "ready", now=0)
        traced = []
        self.database.connection.set_trace_callback(traced.append)
        try:
            self.assertIsNotNone(self.queue.claim("worker", now=0))
        finally:
            self.database.connection.set_trace_callback(None)
        query = next(
            sql for sql in traced if "ORDER BY available_at,created_at,id" in sql
        )
        details = " ".join(
            row[3]
            for row in self.database.connection.execute("EXPLAIN QUERY PLAN " + query)
        )
        self.assertIn("pipeline_ready", details)
        self.assertNotIn("TEMP B-TREE", details)

    def test_benchmark_exercises_real_queries_and_leaves_current_workspace_untouched(
        self,
    ):
        before = list(self.database.connection.iterdump())
        result = benchmark(jobs=20, page_size=3, iterations=2)
        self.assertEqual(result["jobs"], 21)
        self.assertEqual(result["anchor"], 10)
        for value in result["results"].values():
            self.assertEqual(value["returned"], 3)
            self.assertGreaterEqual(value["median_ms"], 0)
            self.assertTrue(value["query_plan"])
        self.assertEqual(list(self.database.connection.iterdump()), before)
