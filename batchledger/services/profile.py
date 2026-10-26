"""Complete bounded profiles tied to a verified immutable source identity."""

from collections.abc import Iterator
from contextlib import closing
from dataclasses import asdict
import hashlib

from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.ingest import DatasetProfile, ProfileOptions, profile_records
from batchledger.ingest.schema import schema_from_profile
from batchledger.storage.catalog import Catalog
from batchledger.storage.models import Dataset


def _inspect(
    catalog: Catalog, reference: str, options: ProfileOptions | None
) -> tuple[Dataset, DatasetProfile, ProfileOptions]:
    selected = ProfileOptions() if options is None else options
    if not isinstance(selected, ProfileOptions):
        raise ValidationError("options must be ProfileOptions")
    source = catalog.resolve(reference)
    catalog.datasets.verify(source.id)
    hasher = hashlib.sha256()
    with closing(catalog.records(source.id)) as records:

        def observed_records() -> Iterator[dict]:
            for record in records:
                hasher.update((canonical_json(record) + "\n").encode("utf-8"))
                yield record

        report = profile_records(observed_records(), selected)
    if report.rows != source.row_count or hasher.hexdigest() != source.content_hash:
        raise IntegrityError("profile input no longer matches the catalog snapshot")
    return source, report, selected


def _evidence(source: Dataset, options: ProfileOptions) -> dict:
    return {
        "complete": True,
        "source_id": source.id,
        "source_content_hash": source.content_hash,
        "limits": asdict(options),
    }


def profile_dataset(
    catalog: Catalog, reference: str, options: ProfileOptions | None = None
) -> dict:
    """Inspect every row without publishing data, aliases or audit events."""
    source, report, selected = _inspect(catalog, reference, options)
    return {**report.to_dict(), **_evidence(source, selected)}


def infer_dataset_schema(
    catalog: Catalog, reference: str, options: ProfileOptions | None = None
) -> dict:
    """Return descriptive evidence; observed types never coerce source records."""
    source, report, selected = _inspect(catalog, reference, options)
    return {**schema_from_profile(report).to_dict(), **_evidence(source, selected)}
