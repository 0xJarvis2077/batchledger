"""Publish transformation output with separately stored replay evidence."""

from collections.abc import Iterator

from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import name
from batchledger.transform import (
    TransformPlan,
    TransformResult,
    replay_result,
    transform_records,
    verify_result,
)


def lineage_records(lineage: dict) -> Iterator[dict]:
    yield {
        "section": "summary",
        "value": {
            key: value
            for key, value in lineage.items()
            if key not in ("rows", "stages")
        },
    }
    for stage in lineage["stages"]:
        yield {"section": "stage", "value": stage}
    for mapping in lineage["rows"]:
        yield {"section": "row", "value": mapping}


def run_transform(
    catalog: Catalog, reference: str, label: str, plan: TransformPlan
) -> dict:
    """Compute before writing; final output is the publication pointer to evidence."""
    name(label, "transform result name")
    if len(label) > 110:
        raise ValidationError("transform result name must be at most 110 characters")
    source = catalog.resolve(reference)
    values = catalog.records(source.id)
    try:
        result = transform_records(values, plan)
    finally:
        close = getattr(values, "close", None)
        if close is not None:
            close()
    verify_result(result, plan)
    if result.lineage["input_digest"] != source.content_hash:
        raise IntegrityError("transform input no longer matches its catalog hash")
    specification = catalog.put(
        label + ".plan", [plan.to_dict()], {"kind": "transform_plan"}
    )
    evidence = catalog.put(
        label + ".lineage",
        lineage_records(result.lineage),
        {"kind": "transform_lineage", "plan_id": specification.id},
        source.id,
    )
    output = catalog.put(
        label,
        result.records,
        {
            "kind": "transform_output",
            "plan_id": specification.id,
            "lineage_id": evidence.id,
            "plan_digest": plan.fingerprint,
        },
        source.id,
    )
    return {
        "dataset_id": output.id,
        "lineage_id": evidence.id,
        "plan_id": specification.id,
        "row_count": output.row_count,
        "content_hash": output.content_hash,
    }


def replay_transform(catalog: Catalog, reference: str) -> dict:
    """Read recorded evidence, recompute the plan, and compare values and ancestry."""
    output = catalog.resolve(reference)
    if output.metadata.get("kind") != "transform_output" or output.parent_id is None:
        raise ValidationError("reference is not a replayable transform output")
    plans = list(catalog.records(output.metadata["plan_id"]))
    if len(plans) != 1:
        raise IntegrityError("stored transformation plan has an invalid shape")
    plan = TransformPlan.from_dict(plans[0])
    lineage: dict = {"rows": [], "stages": []}
    for entry in catalog.records(output.metadata["lineage_id"]):
        if entry["section"] == "summary":
            lineage.update(entry["value"])
        elif entry["section"] == "stage":
            lineage["stages"].append(entry["value"])
        elif entry["section"] == "row":
            lineage["rows"].append(entry["value"])
        else:
            raise IntegrityError("unknown stored lineage section")
    expected = TransformResult(list(catalog.records(output.id)), lineage)
    values = catalog.records(output.parent_id)
    try:
        replay_result(values, plan, expected)
    finally:
        close = getattr(values, "close", None)
        if close is not None:
            close()
    return {"dataset_id": output.id, "replayed": True, "row_count": output.row_count}
