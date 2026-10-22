"""Run the documented synthetic intake, quarantine and aggregation workflow."""

import argparse
from pathlib import Path

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import ConflictError, IntegrityError
from batchledger.quality import QualitySpec
from batchledger.services.intake import import_source
from batchledger.services.quality import load_quality_report, run_quality
from batchledger.services.transform import replay_transform, run_transform
from batchledger.storage.catalog import Catalog
from batchledger.storage.health import verify_catalog
from batchledger.storage.workspace import Workspace
from batchledger.transform import TransformPlan


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def load_example(name: str) -> dict:
    """Read repository-owned synthetic configuration with strict JSON parsing."""
    return parse_json((EXAMPLES / name).read_text(encoding="utf-8"))


def run_demo(destination: Path) -> dict:
    """Create a fresh demonstration directory and return its verifiable results.

    Existing directories are refused before opening a workspace. All data is
    synthetic; CSV identifiers remain strings and money stays in integer cents.
    The JSONL file is a simple local view, not an M6 delivery bundle.
    """
    destination = Path(destination).absolute()
    try:
        destination.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise ConflictError("demo destination already exists; choose a new path") from exc
    workspace = destination / "workspace"
    Workspace.initialize(workspace)
    normalize = TransformPlan.from_dict(load_example("normalize-plan.json"))
    aggregate = TransformPlan.from_dict(load_example("aggregate-plan.json"))
    quality_data = load_example("quality-spec.json")
    quality = QualitySpec.from_dict(quality_data)
    strict_data = {**quality_data, "max_errors": 0}
    strict = QualitySpec.from_dict(strict_data)
    with Catalog(workspace) as catalog:
        raw = import_source(catalog, "orders.raw", EXAMPLES / "orders.csv")
        typed = run_transform(catalog, raw.id, "orders.typed", normalize)
        checked = run_quality(catalog, typed["dataset_id"], "orders.quality", quality)
        if not checked["passed"]:
            raise IntegrityError("synthetic quarantine example unexpectedly failed")
        clean = checked["dataset_id"]
        strict_result = run_quality(catalog, clean, "orders.strict", strict)
        if not strict_result["passed"]:
            raise IntegrityError("accepted partition failed the strict quality gate")
        output = run_transform(catalog, clean, "orders.totals", aggregate)
        references = {
            "raw": raw.id,
            "typed": typed["dataset_id"],
            "clean": clean,
            "quarantine": checked["rejected_id"],
            "quality-report": checked["report_id"],
            "totals": output["dataset_id"],
        }
        for alias, identity in references.items():
            catalog.aliases.set(alias, identity)
        records = list(catalog.records(output["dataset_id"]))
        report = load_quality_report(catalog, checked["report_id"])
        replay_transform(catalog, typed["dataset_id"])
        replay_transform(catalog, output["dataset_id"])
        verification = verify_catalog(catalog)
        result = {
            "workspace": str(workspace),
            "datasets": references,
            "counts": report["counts"],
            "quality_passed": checked["passed"],
            "strict_passed": strict_result["passed"],
            "totals": records,
            "verified": verification["verified"],
        }
    with (destination / "totals.jsonl").open("x", encoding="utf-8", newline="\n") as text:
        for record in records:
            text.write(canonical_json(record) + "\n")
    (destination / "strict-spec.json").write_text(
        canonical_json(strict_data) + "\n", encoding="utf-8"
    )
    (destination / "result.json").write_text(
        canonical_json(result) + "\n", encoding="utf-8"
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".demo-output"))
    args = parser.parse_args()
    print(canonical_json(run_demo(args.output)))


if __name__ == "__main__":
    main()
