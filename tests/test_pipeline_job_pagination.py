"""Stable keyset pages for real queues, including filtered and changing state."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main
from batchledger.errors import NotFoundError, ValidationError
from batchledger.pipeline import JobQueue
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace


class JobPaginationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.queue = JobQueue(self.catalog.database)
        self.plan = {"version": 1, "steps": [{"id": "work", "kind": "noop"}]}

    def enqueue(self, times):
        return [
            self.queue.enqueue(self.plan, f"request-{index}", now=at)
            for index, at in enumerate(times)
        ]

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(self.workspace), *arguments])
        return status, output.getvalue(), errors.getvalue()

    def test_list_without_cursor_keeps_tuple_contract_and_creation_order(self):
        jobs = self.enqueue([5, 3, 3, 5, 4, 3])
        expected = tuple(sorted(jobs, key=lambda job: (job.created_at, job.id)))
        self.assertEqual(self.queue.list(), expected)
        self.assertEqual(self.queue.list(limit=2), expected[:2])

    def test_same_timestamp_pages_have_no_gaps_or_repeated_jobs(self):
        jobs = self.enqueue([5, 3, 3, 5, 4, 3, 5])
        expected = sorted(jobs, key=lambda job: (job.created_at, job.id))
        seen = []
        after = None
        while True:
            page, cursor = self.queue.list_page(limit=2, after=after)
            self.assertIsInstance(page, tuple)
            seen.extend(page)
            if cursor is None:
                break
            self.assertEqual(cursor, page[-1].id)
            after = cursor
        self.assertEqual(seen, expected)
        self.assertEqual(len({job.id for job in seen}), len(jobs))

    def test_list_cursor_uses_creation_time_before_job_id(self):
        jobs = sorted(
            self.enqueue([3, 3, 4, 4]), key=lambda job: (job.created_at, job.id)
        )
        self.assertEqual(self.queue.list(after=jobs[1].id), tuple(jobs[2:]))
        self.assertEqual(self.queue.list(after=jobs[-1].id), ())

    def test_filtered_cursor_can_anchor_a_job_in_another_state(self):
        jobs = self.enqueue([1, 2, 3, 4, 5])
        self.queue.cancel(jobs[1].id, now=10)
        self.queue.cancel(jobs[3].id, now=10)
        page, after = self.queue.list_page(state="pending", after=jobs[1].id, limit=1)
        self.assertEqual([job.id for job in page], [jobs[2].id])
        self.assertEqual(after, jobs[2].id)
        page, after = self.queue.list_page(state="pending", after=after, limit=1)
        self.assertEqual([job.id for job in page], [jobs[4].id])
        self.assertIsNone(after)
        self.assertEqual(
            [job.id for job in self.queue.list(state="cancelled", after=jobs[0].id)],
            [jobs[1].id, jobs[3].id],
        )

    def test_state_changes_do_not_invalidate_cursor_or_shift_remaining_jobs(self):
        jobs = self.enqueue([1, 2, 3, 4])
        page, after = self.queue.list_page(state="pending", limit=1)
        self.assertEqual(page[0].id, jobs[0].id)
        self.queue.cancel(jobs[0].id, now=10)
        self.queue.cancel(jobs[1].id, now=10)
        page, after = self.queue.list_page(state="pending", limit=1, after=after)
        self.assertEqual([job.id for job in page], [jobs[2].id])
        self.assertEqual(after, jobs[2].id)
        page, after = self.queue.list_page(state="pending", limit=1, after=after)
        self.assertEqual([job.id for job in page], [jobs[3].id])
        self.assertIsNone(after)

    def test_new_job_after_cursor_can_be_seen_on_following_page(self):
        first, second = self.enqueue([1, 2])
        page, after = self.queue.list_page(limit=1)
        self.assertEqual(page, (first,))
        third = self.queue.enqueue(self.plan, "later", now=3)
        self.assertEqual(self.queue.list(after=after), (second, third))

    def test_empty_and_exactly_full_pages_have_no_next_cursor(self):
        self.assertEqual(self.queue.list_page(limit=2), ((), None))
        jobs = self.enqueue([1, 2])
        self.assertEqual(self.queue.list_page(limit=2), (tuple(jobs), None))
        self.assertEqual(self.queue.list_page(state="dead", limit=1), ((), None))
        self.assertEqual(self.queue.list_page(after=jobs[-1].id), ((), None))

    def test_filtered_lookahead_does_not_count_nonmatching_jobs(self):
        first, second = self.enqueue([1, 2])
        self.queue.cancel(second.id, now=3)
        self.assertEqual(
            self.queue.list_page(state="pending", limit=1), ((first,), None)
        )

    def test_maximum_page_limit_retains_one_row_lookahead(self):
        jobs = self.enqueue(range(1001))
        page, after = self.queue.list_page(limit=1000)
        self.assertEqual(len(page), 1000)
        self.assertEqual(after, jobs[999].id)
        self.assertEqual(
            self.queue.list_page(limit=1000, after=after), ((jobs[1000],), None)
        )
        self.assertEqual(len(self.queue.list(limit=1000)), 1000)

    def test_invalid_limits_and_filters_remain_domain_errors(self):
        for method in (self.queue.list, self.queue.list_page):
            for limit in (0, -1, 1001, True, None, 1.5):
                with self.subTest(method=method.__name__, limit=limit):
                    with self.assertRaises(ValidationError):
                        method(limit=limit)
            with self.assertRaisesRegex(ValidationError, "state"):
                method(state="unknown")

    def test_bad_cursor_shapes_and_missing_ids_have_distinct_errors(self):
        for method in (self.queue.list, self.queue.list_page):
            for after in (
                "",
                "missing",
                "A" * 32,
                "g" * 32,
                "a" * 31,
                1,
                False,
                [],
                {},
            ):
                with self.subTest(method=method.__name__, after=after):
                    with self.assertRaisesRegex(ValidationError, "cursor"):
                        method(after=after)
            with self.assertRaises(NotFoundError):
                method(after="0" * 32)

    def test_paging_does_not_mutate_jobs_events_or_checkpoints(self):
        jobs = self.enqueue([1, 2, 3])
        before_jobs = self.queue.list()
        before_events = {job.id: self.queue.events(job.id) for job in jobs}
        self.queue.list_page(limit=1)
        self.queue.list_page(state="pending", limit=1, after=jobs[1].id)
        self.assertEqual(self.queue.list(), before_jobs)
        for job in jobs:
            self.assertEqual(self.queue.events(job.id), before_events[job.id])
            self.assertEqual(self.queue.checkpoints(job.id), {})

    def test_cli_pages_expose_continuation_only_when_more_jobs_exist(self):
        jobs = self.enqueue([2, 2, 2])
        expected = sorted(job.id for job in jobs)
        seen = []
        after_arguments = ()
        while True:
            status, output, errors = self.invoke(
                "jobs", "--limit", "1", *after_arguments
            )
            self.assertEqual((status, errors), (0, ""))
            value = json.loads(output)
            seen.extend(job["id"] for job in value["jobs"])
            if value["next_after"] is None:
                break
            after_arguments = ("--after", value["next_after"])
        self.assertEqual(seen, expected)
        status, output, errors = self.invoke("jobs", "--after", expected[-1])
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(output), {"jobs": [], "next_after": None})

    def test_cli_filter_and_changed_anchor_state_work_together(self):
        first, second, third = self.enqueue([1, 2, 3])
        self.queue.cancel(first.id, now=4)
        self.queue.cancel(second.id, now=4)
        status, output, errors = self.invoke(
            "jobs", "--state", "pending", "--limit", "1", "--after", first.id
        )
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual([job["id"] for job in json.loads(output)["jobs"]], [third.id])
        self.assertIsNone(json.loads(output)["next_after"])

    def test_cli_cursor_and_limit_errors_are_structured(self):
        for arguments, code, error in (
            (("--after", "invalid"), 2, "validation_error"),
            (("--after", "0" * 32), 3, "not_found"),
            (("--limit", "1001"), 2, "validation_error"),
            (("--limit", "0"), 2, "validation_error"),
        ):
            with self.subTest(arguments=arguments):
                status, output, errors = self.invoke("jobs", *arguments)
                self.assertEqual(status, code)
                self.assertEqual(output, "")
                self.assertEqual(json.loads(errors)["error"], error)
