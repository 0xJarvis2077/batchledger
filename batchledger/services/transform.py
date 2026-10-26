"""Preview or publish transformations computed from verified immutable inputs."""

from collections.abc import Iterator

from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import content_id, integer, name
from batchledger.storage.models import Dataset
from batchledger.transform import (
    TransformPlan,
    TransformResult,
    replay_result,
    transform_records,
    verify_result,
)


SAMPLE_BYTE_LIMIT = 1048576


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


def _compute_transform(
    catalog: Catalog, reference: str, plan: TransformPlan
) -> tuple[Dataset, TransformResult]:
    """Resolve once, verify, and execute the full plan before any publication."""
    source = catalog.resolve(reference)
    catalog.datasets.verify(source.id)
    values = catalog.records(source.id)
    try:
        result = transform_records(values, plan)
    finally:
        close = getattr(values, "close", None)
        if close is not None:
            close()
    verify_result(result, plan)
    if (
        result.lineage["input_digest"] != source.content_hash
        or result.lineage["input_count"] != source.row_count
    ):
        raise IntegrityError("transform input no longer matches its catalog hash")
    return source, result


def preview_transform(
    catalog: Catalog,
    reference: str,
    plan: TransformPlan,
    sample_limit: int = 5,
) -> dict:
    """Compute every output, returning exact receipts and a bounded output prefix.

    Sample limits affect presentation only. Global transformations and failures
    after the sampled rows have exactly the same semantics as formal publication.
    The sample byte budget includes its JSON array and row-location envelopes.
    """
    integer(sample_limit, "sample_limit", 0, 100)
    source, result = _compute_transform(catalog, reference, plan)
    sample: list[dict] = []
    sample_bytes = 2  # The canonical empty JSON array is two bytes.
    for index, record in enumerate(result.records, 1):
        if len(sample) >= sample_limit:
            break
        entry = {"output_row": index, "record": record}
        entry_bytes = len(canonical_json(entry).encode("utf-8"))
        addition = entry_bytes + bool(sample)
        if sample_bytes + addition > SAMPLE_BYTE_LIMIT:
            break
        sample.append(entry)
        sample_bytes += addition
    return {
        "source_id": source.id,
        "complete": True,
        **{key: value for key, value in result.lineage.items() if key != "rows"},
        "sample": sample,
        "sample_limit": sample_limit,
        "sample_bytes": sample_bytes,
        "sample_byte_limit": SAMPLE_BYTE_LIMIT,
        "sample_omitted": len(result.records) - len(sample),
    }


def run_transform(
    catalog: Catalog, reference: str, label: str, plan: TransformPlan
) -> dict:
    """Compute before writing; final output is the publication pointer to evidence."""
    name(label, "transform result name")
    if len(label) > 110:
        raise ValidationError("transform result name must be at most 110 characters")
    source, result = _compute_transform(catalog, reference, plan)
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


def replay_evidence(
    catalog: Catalog, output: Dataset
) -> tuple[Dataset, Dataset, Dataset]:
    """Resolve immutable evidence references and verify every linked snapshot."""
    try:
        plan_id = content_id(output.metadata.get("plan_id"))
        evidence_id = content_id(output.metadata.get("lineage_id"))
        content_id(output.metadata.get("plan_digest"))
        source_id = content_id(output.parent_id)
        source = catalog.datasets.get(source_id)
        specification = catalog.datasets.get(plan_id)
        evidence = catalog.datasets.get(evidence_id)
    except (ValidationError, NotFoundError) as exc:
        raise IntegrityError(
            "transform evidence reference is invalid or missing"
        ) from exc
    for snapshot in (output, source, specification, evidence):
        catalog.datasets.verify(snapshot.id)
    if (
        specification.metadata.get("kind") != "transform_plan"
        or specification.parent_id is not None
        or evidence.metadata.get("kind") != "transform_lineage"
        or evidence.metadata.get("plan_id") != specification.id
        or evidence.parent_id != source.id
    ):
        raise IntegrityError("transform evidence ancestry or metadata is inconsistent")
    return source, specification, evidence


def read_lineage(catalog: Catalog, evidence: Dataset, stages: int, rows: int) -> dict:
    """Read the closed, ordered summary/stage/row envelope emitted by this service."""
    if evidence.row_count != 1 + stages + rows:
        raise IntegrityError("stored lineage section count is inconsistent")
    lineage: dict = {"rows": [], "stages": []}
    values = catalog.records(evidence.id)
    try:
        for index, entry in enumerate(values):
            expected = (
                "summary" if index == 0 else "stage" if index <= stages else "row"
            )
            if (
                set(entry) != {"section", "value"}
                or entry["section"] != expected
                or not isinstance(entry["value"], dict)
            ):
                raise IntegrityError("invalid stored lineage section")
            if expected == "summary":
                if {"rows", "stages"} & entry["value"].keys():
                    raise IntegrityError("lineage summary cannot replace section lists")
                lineage.update(entry["value"])
            elif expected == "stage":
                lineage["stages"].append(entry["value"])
            else:
                lineage["rows"].append(entry["value"])
    finally:
        close = getattr(values, "close", None)
        if close is not None:
            close()
    return lineage


def replay_transform(catalog: Catalog, reference: str) -> dict:
    """Read recorded evidence, recompute the plan, and compare values and ancestry."""
    output = catalog.resolve(reference)
    if output.metadata.get("kind") != "transform_output" or output.parent_id is None:
        raise ValidationError("reference is not a replayable transform output")
    source, specification, evidence = replay_evidence(catalog, output)
    plans = list(catalog.records(specification.id, limit=2))
    if len(plans) != 1:
        raise IntegrityError("stored transformation plan has an invalid shape")
    try:
        plan = TransformPlan.from_dict(plans[0])
    except ValidationError as exc:
        raise IntegrityError("stored transformation plan is invalid") from exc
    if output.metadata["plan_digest"] != plan.fingerprint:
        raise IntegrityError("stored plan digest does not match output metadata")
    if source.row_count > plan.max_rows or output.row_count > plan.max_rows:
        raise IntegrityError("stored transformation exceeds plan row budget")
    lineage = read_lineage(catalog, evidence, len(plan.operations), output.row_count)
    expected = TransformResult(list(catalog.records(output.id)), lineage)
    values = catalog.records(source.id)
    try:
        replay_result(values, plan, expected)
    finally:
        close = getattr(values, "close", None)
        if close is not None:
            close()
    return {"dataset_id": output.id, "replayed": True, "row_count": output.row_count}
