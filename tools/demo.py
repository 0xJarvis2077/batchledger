"""Run the documented synthetic workflow through the durable job queue."""

import argparse
from pathlib import Path

from batchledger.codec import canonical_json, parse_json
from batchledger.delivery import (
    ExportOptions,
    diff_datasets,
    export_dataset,
    export_jsonl,
    verify_bundle,
)
from batchledger.errors import ConflictError, IntegrityError
from batchledger.pipeline import JobQueue, RetryPolicy, Runner
from batchledger.quality import QualitySpec
from batchledger.services.backup import verify_backup
from batchledger.services.pipeline import builtin_handlers, prepare_plan
from batchledger.services.quality import (
    load_quality_report,
    preview_quality,
    run_quality,
)
from batchledger.services.quality_replay import replay_quality
from batchledger.services.transform import replay_transform
from batchledger.storage.catalog import Catalog
from batchledger.storage.atomic import write_text
from batchledger.storage.backup import backup_catalog
from batchledger.storage.health import verify_catalog
from batchledger.storage.workspace import Workspace


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def load_example(name: str) -> dict:
    """Read repository-owned synthetic configuration with strict JSON parsing."""
    return parse_json((EXAMPLES / name).read_text(encoding="utf-8"))


def run_demo(destination: Path) -> dict:
    """Create a fresh demonstration directory and return its verifiable results.

    Existing directories are refused before opening a workspace. All data is
    synthetic; CSV identifiers remain strings and money stays in integer cents.
    Queue checkpoints, a strict accepted-partition check, lineage replay and an
    independently verified delivery bundle make every milestone observable.
    """
    destination = Path(destination).absolute()
    try:
        destination.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise ConflictError(
            "demo destination already exists; choose a new path"
        ) from exc
    workspace = destination / "workspace"
    Workspace.initialize(workspace)
    quality_data = load_example("quality-spec.json")
    strict_data = {**quality_data, "max_errors": 0}
    strict = QualitySpec.from_dict(strict_data)
    with Catalog(workspace) as catalog:
        definition = load_example("pipeline-plan.json")
        preview = prepare_plan(catalog, definition, EXAMPLES)
        write_text(
            destination / "pipeline-preview.json",
            canonical_json(
                {
                    "plan_hash": preview.identity,
                    "plan": preview.to_dict(),
                    "ordered_steps": [step.id for step in preview.ordered_steps()],
                }
            )
            + "\n",
        )
        plan = prepare_plan(
            catalog, definition, EXAMPLES, expected_plan_hash=preview.identity
        )
        queue = JobQueue(catalog.database)
        policy = RetryPolicy(max_attempts=2, base_delay=0)
        job = queue.enqueue(plan, "demo-orders-v1", retry_policy=policy)
        runner = Runner(queue, builtin_handlers(catalog))
        finished = runner.run_once("demo-worker", lease_seconds=300)
        if finished is None or finished.state != "succeeded" or finished.result is None:
            detail = "no job claimed" if finished is None else finished.last_error
            raise IntegrityError(f"synthetic pipeline did not succeed: {detail}")
        repeated = queue.enqueue(plan, "demo-orders-v1", retry_policy=policy)
        if repeated.id != job.id or runner.run_once("demo-worker") is not None:
            raise IntegrityError("completed synthetic job was not idempotent")
        steps = finished.result["steps"]
        raw, typed, checked, output = (
            steps["intake"],
            steps["normalize"],
            steps["quality"],
            steps["totals"],
        )
        if not checked["passed"]:
            raise IntegrityError("synthetic quarantine example unexpectedly failed")
        clean = checked["dataset_id"]
        quality_preview = preview_quality(catalog, typed["dataset_id"], strict)
        if quality_preview["passed"]:
            raise IntegrityError("strict preview must detect the synthetic bad row")
        write_text(
            destination / "quality-preview.json", canonical_json(quality_preview) + "\n"
        )
        strict_result = run_quality(catalog, clean, "orders.strict", strict)
        if not strict_result["passed"]:
            raise IntegrityError("accepted partition failed the strict quality gate")
        references = {
            "raw": raw["dataset_id"],
            "typed": typed["dataset_id"],
            "clean": clean,
            "quarantine": checked["rejected_id"],
            "quality-report": checked["report_id"],
            "quality-receipt": checked["receipt_id"],
            "strict-receipt": strict_result["receipt_id"],
            "totals": output["dataset_id"],
        }
        for alias, identity in references.items():
            catalog.aliases.set(alias, identity)
        records = list(catalog.records(output["dataset_id"]))
        report = load_quality_report(catalog, checked["report_id"])
        replay_transform(catalog, typed["dataset_id"])
        replay_transform(catalog, output["dataset_id"])
        quality_replays = {
            "quarantine": replay_quality(catalog, checked["receipt_id"]),
            "strict": replay_quality(catalog, strict_result["receipt_id"]),
        }
        difference = diff_datasets(
            catalog, typed["dataset_id"], clean, keys=["order_id"], sample_limit=0
        )
        delivery = export_dataset(
            catalog,
            output["dataset_id"],
            destination / "delivery.zip",
            ExportOptions(include_csv=True),
        )
        verification = verify_catalog(catalog)
        jsonl = export_jsonl(
            catalog, output["dataset_id"], destination / "totals.jsonl"
        )
        backup = backup_catalog(catalog.database, destination / "backup.sqlite3")
        result = {
            "workspace": str(workspace),
            "datasets": references,
            "counts": report["counts"],
            "quality_passed": checked["passed"],
            "strict_passed": strict_result["passed"],
            "totals": records,
            "verified": verification["verified"],
            "diff_counts": difference["counts"],
            "delivery": delivery,
            "jsonl_export": jsonl,
            "quality_preview": quality_preview,
            "quality_replays": quality_replays,
            "backup": backup,
            "queue_status": queue.status(),
            "pipeline": {
                "job_id": job.id,
                "state": finished.state,
                "attempts": finished.attempts,
                "checkpoint_steps": sorted(queue.checkpoints(job.id)),
                "idempotency_reused": repeated.id == job.id,
                "plan_hash": plan.identity,
            },
        }
    result["bundle_verification"] = verify_bundle(
        destination / "delivery.zip", expected_sha256=delivery["sha256"]
    )
    result["backup_verification"] = verify_backup(
        destination / "backup.sqlite3", expected_sha256=backup["sha256"]
    )
    write_text(destination / "strict-spec.json", canonical_json(strict_data) + "\n")
    write_text(destination / "result.json", canonical_json(result) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".demo-output"))
    args = parser.parse_args()
    print(canonical_json(run_demo(args.output)))


if __name__ == "__main__":
    main()
