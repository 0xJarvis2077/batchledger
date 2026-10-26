"""Durable submission, worker execution and operator inspection commands."""

import argparse
from pathlib import Path

from batchledger.input_files import read_json_file
from batchledger.pipeline import JobQueue, PipelinePlan, RetryPolicy, Runner
from batchledger.pipeline.health import verify_queue
from batchledger.pipeline.inspection import preview_recovery, queue_status
from batchledger.pipeline.validation import positive_integer
from batchledger.services.pipeline import builtin_handlers, prepare_plan
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import integer


def register(subparsers: argparse._SubParsersAction) -> None:
    check = subparsers.add_parser(
        "pipeline-check", help="validate and preview a plan without enqueueing it"
    )
    check.add_argument("plan", type=Path)
    check.set_defaults(handler=check_pipeline)
    submit = subparsers.add_parser(
        "pipeline-submit", help="validate and enqueue a reproducible pipeline"
    )
    submit.add_argument("plan", type=Path)
    submit.add_argument("--key", required=True)
    submit.add_argument(
        "--expected-plan-hash", help="require the plan_hash returned by pipeline-check"
    )
    submit.add_argument("--max-attempts", type=int, default=3)
    submit.add_argument("--retry-delay", type=float, default=1.0)
    submit.set_defaults(handler=submit_pipeline)
    worker = subparsers.add_parser(
        "worker", help="run up to N currently available jobs"
    )
    worker.add_argument("--id", default="local-worker")
    worker.add_argument("--lease-seconds", type=float, default=60.0)
    worker.add_argument("--max-jobs", type=int, default=1)
    worker.set_defaults(handler=run_worker)
    jobs = subparsers.add_parser("jobs", help="list durable jobs")
    jobs.add_argument("--state")
    jobs.add_argument("--limit", type=int, default=100)
    jobs.add_argument("--after", help="continue after a previously returned job ID")
    jobs.set_defaults(handler=list_jobs)
    status = subparsers.add_parser(
        "queue-status", help="summarize all jobs, readiness and expired leases"
    )
    status.set_defaults(handler=show_queue_status)
    verify = subparsers.add_parser(
        "verify-queue",
        help="verify persisted queue evidence without running or recovering jobs",
        description="Read-only verification of version-one queue execution evidence.",
    )
    verify.add_argument("--max-policy-bytes", type=int, default=1_048_576)
    verify.add_argument("--max-event-bytes", type=int, default=1_048_576)
    verify.set_defaults(handler=verify_queue_storage)
    recover = subparsers.add_parser(
        "recover-jobs", help="recover expired leases without running any job"
    )
    recover.add_argument("--limit", type=int, default=100)
    recover.add_argument(
        "--dry-run", action="store_true", help="preview expired leases without changes"
    )
    recover.set_defaults(handler=recover_jobs)
    for command, callback in (
        ("job", show_job),
        ("job-events", show_events),
        ("cancel", cancel_job),
        ("retry", retry_job),
        ("checkpoints", show_checkpoints),
    ):
        parser = subparsers.add_parser(command)
        parser.add_argument("id")
        if command == "job-events":
            parser.add_argument("--after", type=int, default=0)
            parser.add_argument("--limit", type=int, default=100)
        parser.set_defaults(handler=callback)


def _prepare_file(
    catalog: Catalog, path: Path, *, expected_plan_hash: str | None = None
) -> PipelinePlan:
    definition = read_json_file(path, 8 * 1048576, "pipeline file exceeds 8 MiB")
    return prepare_plan(
        catalog,
        definition,
        path.resolve().parent,
        expected_plan_hash=expected_plan_hash,
    )


def check_pipeline(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        plan = _prepare_file(catalog, args.plan)
        return {
            "valid": True,
            "plan_hash": plan.identity,
            "ordered_steps": [step.id for step in plan.ordered_steps()],
            "plan": plan.to_dict(),
        }


def submit_pipeline(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        plan = _prepare_file(
            catalog, args.plan, expected_plan_hash=args.expected_plan_hash
        )
        policy = RetryPolicy(
            max_attempts=args.max_attempts, base_delay=args.retry_delay
        )
        return (
            JobQueue(catalog.database)
            .enqueue(plan, args.key, retry_policy=policy)
            .to_dict()
        )


def run_worker(args: argparse.Namespace) -> dict:
    integer(args.max_jobs, "max_jobs", 1, 1000)
    with Catalog(args.workspace) as catalog:
        queue = JobQueue(catalog.database)
        runner = Runner(queue, builtin_handlers(catalog))
        jobs = []
        for _ in range(args.max_jobs):
            job = runner.run_once(args.id, lease_seconds=args.lease_seconds)
            if job is None:
                break
            jobs.append(job.to_dict())
        return {"jobs": jobs, "processed": len(jobs)}


def list_jobs(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        jobs, next_after = JobQueue(catalog.database).list_page(
            state=args.state, limit=args.limit, after=args.after
        )
        return {"jobs": [job.to_dict() for job in jobs], "next_after": next_after}


def recover_jobs(args: argparse.Namespace) -> dict:
    positive_integer(args.limit, "limit", 1000)
    with Catalog(args.workspace) as catalog:
        if args.dry_run:
            return preview_recovery(catalog.database, limit=args.limit)
        return {"recovered": JobQueue(catalog.database).recover(limit=args.limit)}


def show_queue_status(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return queue_status(catalog.database)


def verify_queue_storage(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return verify_queue(
            catalog.database,
            max_policy_bytes=args.max_policy_bytes,
            max_event_bytes=args.max_event_bytes,
        )


def show_job(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return JobQueue(catalog.database).get(args.id).to_dict()


def show_events(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return {
            "events": [
                event.to_dict()
                for event in JobQueue(catalog.database).events(
                    args.id, after=args.after, limit=args.limit
                )
            ]
        }


def cancel_job(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return JobQueue(catalog.database).cancel(args.id).to_dict()


def retry_job(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return JobQueue(catalog.database).retry(args.id).to_dict()


def show_checkpoints(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return {"steps": JobQueue(catalog.database).checkpoints(args.id)}
