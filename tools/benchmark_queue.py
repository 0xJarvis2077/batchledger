"""Measure real keyset pages against disposable synthetic queue data."""

import argparse
import json
from pathlib import Path
import statistics
import tempfile
import time

from batchledger.pipeline import JobQueue
from batchledger.pipeline.validation import positive_integer
from batchledger.storage import Catalog, Workspace


def benchmark(jobs: int = 100_000, page_size: int = 50, iterations: int = 10) -> dict:
    """Return median warm-page timings and the actual SQLite query plans."""
    positive_integer(jobs, "jobs", 1_000_000)
    positive_integer(page_size, "page_size", 1000)
    positive_integer(iterations, "iterations", 100)
    with tempfile.TemporaryDirectory(prefix="batchledger-queue-benchmark-") as folder:
        Workspace.initialize(Path(folder))
        with Catalog(Path(folder)) as catalog:
            queue = JobQueue(catalog.database)
            seed = queue.enqueue(
                {"version": 1, "steps": [{"id": "work", "kind": "noop"}]},
                "seed",
                now=0,
            )
            connection = catalog.database.connection
            row = connection.execute(
                "SELECT * FROM pipeline_jobs WHERE id=?", (seed.id,)
            ).fetchone()
            with catalog.database.transaction():
                connection.executemany(
                    """INSERT INTO pipeline_jobs
                    (id,idempotency_key,request_hash,plan_json,policy_json,state,
                     max_attempts,available_at,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        (
                            f"{index:032x}",
                            f"bench-{index}",
                            row["request_hash"],
                            row["plan_json"],
                            row["policy_json"],
                            "cancelled" if index % 5 == 0 else "pending",
                            3,
                            index,
                            index,
                            index,
                        )
                        for index in range(1, jobs + 1)
                    ),
                )
            anchor = max(1, jobs // 2)
            results = {}
            for state in (None, "pending"):
                samples = []
                traces: list[str] = []
                connection.set_trace_callback(traces.append)
                try:
                    for _ in range(iterations + 1):
                        start = time.perf_counter()
                        page, _ = queue.list_page(
                            state=state, limit=page_size, after=f"{anchor:032x}"
                        )
                        samples.append((time.perf_counter() - start) * 1000)
                finally:
                    connection.set_trace_callback(None)
                query = next(sql for sql in traces if "ORDER BY created_at,id" in sql)
                results["all" if state is None else state] = {
                    "median_ms": round(statistics.median(samples[1:]), 3),
                    "returned": len(page),
                    "query_plan": [
                        row[3]
                        for row in connection.execute("EXPLAIN QUERY PLAN " + query)
                    ],
                }
    return {
        "jobs": jobs + 1,
        "page_size": page_size,
        "anchor": anchor,
        "iterations": iterations,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--jobs",
        type=int,
        default=100_000,
        help="synthetic jobs in addition to one seed",
    )
    parser.add_argument("--page-size", type=int, default=50)
    parser.add_argument(
        "--iterations", type=int, default=10, help="measured pages after one warm-up"
    )
    args = parser.parse_args()
    print(json.dumps(benchmark(args.jobs, args.page_size, args.iterations), indent=2))


if __name__ == "__main__":
    main()
