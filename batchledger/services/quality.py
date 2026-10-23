"""Persist reproducible quality partitions and a final publication receipt."""

from collections.abc import Iterator

from batchledger.errors import IntegrityError, ValidationError
from batchledger.quality import QualitySpec, validate_iter, validate_records
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import name


def report_records(report: dict) -> Iterator[dict]:
    """Keep issue samples and field statistics out of oversized metadata blobs."""
    for key, value in report.items():
        if key == "issues":
            for issue in value:
                yield {"section": "issue", "value": issue}
        elif key == "statistics":
            yield {
                "section": "statistics_summary",
                "value": {k: v for k, v in value.items() if k != "fields"},
            }
            for field, statistics in value["fields"].items():
                yield {
                    "section": "field_statistics",
                    "field": field,
                    "value": statistics,
                }
        else:
            yield {"section": key, "value": value}


def load_quality_report(catalog: Catalog, reference: str) -> dict:
    """Reconstruct a report from its immutable record-oriented representation."""
    dataset = catalog.resolve(reference)
    if dataset.metadata.get("kind") != "quality_report":
        raise ValidationError("reference is not a quality report dataset")
    report: dict = {"issues": [], "statistics": {"fields": {}}}
    for item in catalog.records(dataset.id):
        section = item["section"]
        if section == "issue":
            report["issues"].append(item["value"])
        elif section == "statistics_summary":
            report["statistics"].update(item["value"])
        elif section == "field_statistics":
            report["statistics"]["fields"][item["field"]] = item["value"]
        else:
            report[section] = item["value"]
    return report


def preview_quality(catalog: Catalog, reference: str, spec: QualitySpec) -> dict:
    """Evaluate a proposed specification without publishing partitions or evidence."""
    source = catalog.resolve(reference)
    catalog.datasets.verify(source.id)
    with validate_iter(catalog.records(source.id), spec) as decisions:
        for _ in decisions:
            pass
        report = decisions.report
    if report["content_digest"] != source.content_hash:
        raise IntegrityError("quality input no longer matches the catalog content hash")
    return {"source_id": source.id, **report}


def run_quality(
    catalog: Catalog, reference: str, label: str, spec: QualitySpec
) -> dict:
    """Compute all decisions before publishing immutable, retry-safe snapshots.

    The final receipt is the publication marker. A storage failure can leave
    unreferenced intermediate immutable snapshots; retry reuses them by content
    identity. No receipt exists until every partition and its report is stored.
    """
    name(label, "quality result name")
    if len(label) > 110:
        raise ValidationError("quality result name must be at most 110 characters")
    source = catalog.resolve(reference)
    values = catalog.records(source.id)
    try:
        result = validate_records(values, spec)
    finally:
        close = getattr(values, "close", None)
        if close is not None:
            close()
    if result.report["content_digest"] != source.content_hash:
        raise IntegrityError("quality input no longer matches the catalog content hash")
    specification = catalog.put(
        label + ".spec", [spec.to_dict()], {"kind": "quality_spec"}
    )
    metadata = {
        "source_id": source.id,
        "spec_id": specification.id,
        "spec_digest": spec.fingerprint,
    }
    accepted = catalog.put(
        label + ".accepted",
        result.accepted,
        {**metadata, "kind": "quality_accepted"},
        source.id,
    )
    rejected = catalog.put(
        label + ".rejected",
        result.rejected,
        {**metadata, "kind": "quality_rejected"},
        source.id,
    )
    report = catalog.put(
        label + ".report",
        report_records(result.report),
        {**metadata, "kind": "quality_report"},
        source.id,
    )
    receipt = {
        "dataset_id": accepted.id,
        "rejected_id": rejected.id,
        "report_id": report.id,
        "spec_id": specification.id,
        "passed": result.report["passed"],
        "counts": result.report["counts"],
    }
    publication = catalog.put(
        label + ".receipt",
        [receipt],
        {**metadata, "kind": "quality_receipt"},
        source.id,
    )
    return {**receipt, "receipt_id": publication.id}
