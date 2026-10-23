"""Bind durable job steps to the data workbench's closed set of processors."""

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.ingest import ReadOptions, inspect_source
from batchledger.pipeline import PipelinePlan
from batchledger.quality import QualitySpec
from batchledger.services.intake import import_source
from batchledger.services.quality import run_quality
from batchledger.services.transform import run_transform
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import content_id, name
from batchledger.transform import TransformPlan


def prepare_plan(
    catalog: Catalog,
    value: dict,
    base_directory: Path,
    *,
    expected_plan_hash: str | None = None,
) -> PipelinePlan:
    """Validate every processor before enqueueing and pin source identities.

    Relative file paths resolve against the plan file, not the worker's cwd.
    Local source bytes must remain available until ingestion has checkpointed.
    A changed source fails explicitly instead of silently changing a retry's input.
    """
    if expected_plan_hash is not None:
        try:
            content_id(expected_plan_hash)
        except ValidationError as exc:
            raise ValidationError(
                "expected_plan_hash must be 64 lowercase hexadecimal characters"
            ) from exc
    parsed = PipelinePlan.from_dict(value)
    normalized = parsed.to_dict()
    for step in normalized["steps"]:
        kind, config = step["kind"], step["config"]
        required = (
            {"name", "path"}
            if kind == "ingest"
            else {"name", "spec" if kind == "quality" else "plan"}
        )
        allowed = required | (
            {"options", "source_sha256"} if kind == "ingest" else {"source"}
        )
        if kind not in ("ingest", "quality", "transform"):
            raise ValidationError(f"unsupported built-in step kind: {kind}")
        if not required <= set(config) or set(config) - allowed:
            raise ValidationError(
                f"invalid configuration fields for {kind} step {step['id']}"
            )
        name(config["name"], "step output name")
        if len(config["name"]) > 110:
            raise ValidationError("step output name exceeds 110 characters")
        if kind == "ingest":
            if step["depends_on"]:
                raise ValidationError("ingest steps cannot depend on data steps")
            if not isinstance(config["path"], str) or not config["path"]:
                raise ValidationError("ingest path must be a nonempty string")
            options_data = config.get("options", {})
            if not isinstance(options_data, dict) or set(options_data) - set(
                ReadOptions.__dataclass_fields__
            ):
                raise ValidationError("unknown or invalid ingest options")
            options = ReadOptions(**options_data)
            source_path = Path(config["path"]).expanduser()
            if not source_path.is_absolute():
                source_path = base_directory / source_path
            source_path = source_path.resolve()
            source = inspect_source(source_path, options)
            if "source_sha256" in config and config["source_sha256"] != source.sha256:
                raise IntegrityError(
                    "source does not match the requested pipeline identity"
                )
            config.update(
                path=str(source_path),
                options=asdict(options),
                source_sha256=source.sha256,
            )
        else:
            if "source" in config:
                if step["depends_on"] or not isinstance(config["source"], str):
                    raise ValidationError(
                        "explicit source requires no step dependencies"
                    )
                config["source"] = catalog.resolve(config["source"]).id
            elif len(step["depends_on"]) != 1:
                raise ValidationError(
                    "data steps require exactly one dependency or an explicit source"
                )
            key = "spec" if kind == "quality" else "plan"
            definition = (
                QualitySpec.from_dict(config[key])
                if kind == "quality"
                else TransformPlan.from_dict(config[key])
            )
            config[key] = definition.to_dict()
    prepared = PipelinePlan.from_dict(normalized)
    if expected_plan_hash is not None and prepared.identity != expected_plan_hash:
        raise ConflictError(
            "prepared plan differs from expected_plan_hash; run pipeline-check again"
        )
    return prepared


def _source(config: dict, inputs: dict[str, dict]) -> str:
    if "source" in config:
        return config["source"]
    if len(inputs) != 1:
        raise ValidationError("data step requires exactly one upstream result")
    result = next(iter(inputs.values()))
    identifier = result.get("dataset_id")
    if not isinstance(identifier, str):
        raise ValidationError("upstream result has no dataset_id")
    return identifier


def builtin_handlers(
    catalog: Catalog,
) -> dict[str, Callable[[dict, dict[str, dict]], dict]]:
    """Return handlers bound to one caller-owned catalog connection."""

    def ingest(config: dict, inputs: dict[str, dict]) -> dict:
        options = ReadOptions(**config.get("options", {}))
        path = Path(config["path"])
        current = inspect_source(path, options)
        if current.sha256 != config.get("source_sha256"):
            raise ValidationError(
                "pipeline source changed since submission; submit a new request"
            )
        dataset = import_source(
            catalog,
            config["name"],
            path,
            options,
            expected_sha256=config["source_sha256"],
        )
        return {"dataset_id": dataset.id, "row_count": dataset.row_count}

    def quality(config: dict, inputs: dict[str, dict]) -> dict:
        result = run_quality(
            catalog,
            _source(config, inputs),
            config["name"],
            QualitySpec.from_dict(config["spec"]),
        )
        if not result["passed"]:
            raise ValidationError(
                f"quality gate failed; report dataset: {result['report_id']}"
            )
        return result

    def transform(config: dict, inputs: dict[str, dict]) -> dict:
        return run_transform(
            catalog,
            _source(config, inputs),
            config["name"],
            TransformPlan.from_dict(config["plan"]),
        )

    return {"ingest": ingest, "quality": quality, "transform": transform}
