"""Recompute a published quality decision without creating new snapshots."""

from collections.abc import Iterable, Iterator
from contextlib import closing
from itertools import zip_longest

from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.quality import QualitySpec, validate_iter
from batchledger.services.quality import report_records
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import content_id
from batchledger.storage.models import Dataset


def _single_record(catalog: Catalog, dataset: Dataset) -> dict:
    if dataset.row_count != 1:
        raise IntegrityError(
            "quality receipt and specification require exactly one record"
        )
    with closing(catalog.records(dataset.id, limit=2)) as records:
        values = list(records)
    if len(values) != 1 or not isinstance(values[0], dict):
        raise IntegrityError("invalid quality evidence record")
    return values[0]


def _compare_records(
    expected: Iterable[dict], stored: Iterator[dict], label: str
) -> None:
    missing = object()
    for left, right in zip_longest(expected, stored, fillvalue=missing):
        if (
            left is missing
            or right is missing
            or canonical_json(left) != canonical_json(right)
        ):
            raise IntegrityError(
                f"recomputed quality {label} does not match stored evidence"
            )


def _replay(catalog: Catalog, publication: Dataset) -> dict:
    catalog.datasets.verify(publication.id)
    receipt = _single_record(catalog, publication)
    source_id = content_id(publication.metadata.get("source_id"))
    spec_id = content_id(publication.metadata.get("spec_id"))
    spec_digest = content_id(publication.metadata.get("spec_digest"))
    evidence = {
        "source": catalog.datasets.get(source_id),
        "spec": catalog.datasets.get(spec_id),
        "accepted": catalog.datasets.get(content_id(receipt.get("dataset_id"))),
        "rejected": catalog.datasets.get(content_id(receipt.get("rejected_id"))),
        "report": catalog.datasets.get(content_id(receipt.get("report_id"))),
    }
    if receipt.get("spec_id") != spec_id:
        raise IntegrityError("quality receipt specification reference is inconsistent")
    metadata = {"source_id": source_id, "spec_id": spec_id, "spec_digest": spec_digest}
    for role, dataset in {"receipt": publication, **evidence}.items():
        catalog.datasets.verify(dataset.id)
        if role in ("source", "spec"):
            continue
        if dataset.parent_id != source_id or dataset.metadata != {
            **metadata,
            "kind": "quality_" + role,
        }:
            raise IntegrityError(
                "quality evidence ancestry or metadata is inconsistent"
            )
    specification = evidence["spec"]
    if specification.parent_id is not None or specification.metadata != {
        "kind": "quality_spec"
    }:
        raise IntegrityError("quality specification metadata is inconsistent")
    spec = QualitySpec.from_dict(_single_record(catalog, specification))
    if spec.fingerprint != spec_digest:
        raise IntegrityError("stored quality specification digest does not match")
    source = evidence["source"]
    if source.row_count > spec.max_records:
        raise IntegrityError("quality source exceeds recorded specification budget")
    missing = object()
    with (
        closing(catalog.records(evidence["accepted"].id)) as accepted,
        closing(catalog.records(evidence["rejected"].id)) as rejected,
        validate_iter(catalog.records(source.id), spec) as decisions,
    ):
        for decision in decisions:
            partition = accepted if decision.accepted else rejected
            stored = next(partition, missing)
            if stored is missing or canonical_json(stored) != canonical_json(
                decision.record
            ):
                raise IntegrityError(
                    "quality partition does not match recomputed decision"
                )
        if (
            next(accepted, missing) is not missing
            or next(rejected, missing) is not missing
        ):
            raise IntegrityError("quality partition contains extra records")
        report = decisions.report
    if report["content_digest"] != source.content_hash:
        raise IntegrityError("quality input changed during replay")
    with closing(catalog.records(evidence["report"].id)) as stored_report:
        _compare_records(report_records(report), stored_report, "report")
    expected_receipt = {
        "dataset_id": evidence["accepted"].id,
        "rejected_id": evidence["rejected"].id,
        "report_id": evidence["report"].id,
        "spec_id": specification.id,
        "passed": report["passed"],
        "counts": report["counts"],
    }
    if canonical_json(receipt) != canonical_json(expected_receipt):
        raise IntegrityError("quality receipt does not match recomputed decision")
    return {
        "receipt_id": publication.id,
        "source_id": source.id,
        "replayed": True,
        "passed": report["passed"],
        "counts": report["counts"],
    }


def replay_quality(catalog: Catalog, reference: str) -> dict:
    """Verify linked snapshots and stream-compare a full quality recomputation.

    Both passing and failing quality gates can be replayed successfully. The
    receipt is the publication boundary; an isolated partition is insufficient.
    """
    publication = catalog.resolve(reference)
    if not isinstance(publication.metadata, dict):
        raise IntegrityError("invalid quality receipt metadata")
    if publication.metadata.get("kind") != "quality_receipt":
        raise ValidationError("reference is not a quality receipt dataset")
    try:
        return _replay(catalog, publication)
    except (ValidationError, NotFoundError) as exc:
        raise IntegrityError(
            "quality evidence is invalid, missing or cannot be replayed"
        ) from exc
