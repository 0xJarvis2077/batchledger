"""Version differences by strict composite business keys, with bounded samples."""

import hashlib
from pathlib import Path

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import integer
from batchledger.storage.models import Dataset
from batchledger.delivery.diff_index import DiffIndex, DiffLimits

QUERIES = {
    "added": "SELECT r.key, NULL, r.payload FROM right_rows r LEFT JOIN left_rows l ON l.key=r.key WHERE l.key IS NULL",
    "removed": "SELECT l.key, l.payload, NULL FROM left_rows l LEFT JOIN right_rows r ON l.key=r.key WHERE r.key IS NULL",
    "changed": "SELECT l.key, l.payload, r.payload FROM left_rows l JOIN right_rows r ON l.key=r.key WHERE l.payload<>r.payload",
    "unchanged": "SELECT l.key, l.payload, r.payload FROM left_rows l JOIN right_rows r ON l.key=r.key WHERE l.payload=r.payload",
}


def _load(
    catalog: Catalog, dataset: Dataset, index: DiffIndex, side: str, keys: list[str]
) -> None:
    catalog.datasets.verify(dataset.id)
    hasher = hashlib.sha256()
    count = 0
    source = catalog.records(dataset.id)
    try:
        for record in source:
            index.add(side, record, keys)
            hasher.update(canonical_json(record).encode("utf-8") + b"\n")
            count += 1
    finally:
        close = getattr(source, "close", None)
        if close is not None:
            close()
    if count != dataset.row_count or hasher.hexdigest() != dataset.content_hash:
        raise IntegrityError(
            "Dataset changed or failed integrity checks while indexing"
        )


def changed_fields(before: dict, after: dict) -> list[str]:
    """Distinguish absent fields, null and typed JSON values."""
    return sorted(
        field
        for field in set(before) | set(after)
        if field not in before
        or field not in after
        or canonical_json(before[field]) != canonical_json(after[field])
    )


def diff_datasets(
    catalog: Catalog,
    left: str,
    right: str,
    keys: list[str],
    sample_limit: int = 20,
    limits: DiffLimits | None = None,
    *,
    temporary_directory: Path | None = None,
) -> dict:
    """Compute exact counts and lexically ordered canonical-key samples.

    Both datasets are pinned before iteration. Missing or duplicate keys fail the
    whole operation because silently choosing a duplicate would make diffs depend
    on input ordering. Each side's JSON records remain in temporary SQLite tables.
    """
    if (
        not isinstance(keys, list)
        or not keys
        or any(not isinstance(key, str) or not key for key in keys)
    ):
        raise ValidationError("Diff keys must be a nonempty list of field names")
    if len(keys) != len(set(keys)) or len(keys) > 128:
        raise ValidationError("Diff keys must be unique and contain at most 128 fields")
    integer(sample_limit, "sample_limit", 0, 1000)
    limits = DiffLimits() if limits is None else limits
    if not isinstance(limits, DiffLimits):
        raise ValidationError("limits must be a DiffLimits instance")
    left_dataset = catalog.resolve(left)
    right_dataset = catalog.resolve(right)
    counts: dict[str, int] = {}
    samples: dict[str, list[dict]] = {}
    sample_bytes = 0
    with DiffIndex(limits, temporary_directory) as index:
        _load(catalog, left_dataset, index, "left_rows", keys)
        _load(catalog, right_dataset, index, "right_rows", keys)
        connection = index.connection
        if connection is None:
            raise RuntimeError("Diff index was not opened")
        for category, query in QUERIES.items():
            counts[category] = connection.execute(
                f"SELECT COUNT(*) FROM ({query})"
            ).fetchone()[0]
            selected: list[dict] = []
            for key, before, after in connection.execute(
                query + " ORDER BY 1 LIMIT ?", (sample_limit,)
            ):
                old = parse_json(before) if before is not None else None
                new = parse_json(after) if after is not None else None
                item = {"key": parse_json(key), "before": old, "after": new}
                if category == "changed":
                    if not isinstance(old, dict) or not isinstance(new, dict):
                        raise IntegrityError(
                            "Comparison index contains a non-object record"
                        )
                    item["changed_fields"] = changed_fields(old, new)
                size = len(canonical_json(item).encode("utf-8"))
                if sample_bytes + size > limits.max_sample_bytes:
                    break
                selected.append(item)
                sample_bytes += size
            samples[category] = selected
    return {
        "version": 1,
        "left_id": left_dataset.id,
        "right_id": right_dataset.id,
        "keys": list(keys),
        "counts": counts,
        "samples": samples,
        "sample_limit": sample_limit,
        "sample_bytes": sample_bytes,
        "omitted_samples": {
            category: count - len(samples[category])
            for category, count in counts.items()
        },
        "sample_order": "canonical-key-lexicographic",
    }
