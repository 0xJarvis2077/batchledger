"""Redundant semantic provenance that must agree with the immutable header."""

from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError
from batchledger.delivery.manifest import exact_keys


def make_provenance(dataset: dict) -> dict:
    """Describe the snapshot without incorporating the export path or wall clock."""
    return {
        "version": 1,
        "dataset_id": dataset["id"],
        "parent_id": dataset["parent_id"],
        "source_name": dataset["name"],
        "metadata": dataset["metadata"],
        "created_at": dataset["created_at"],
    }


def verify_provenance(value: dict, dataset: dict) -> None:
    expected = make_provenance(dataset)
    exact_keys(value, set(expected), "provenance")
    if canonical_json(value) != canonical_json(expected):
        raise IntegrityError("Provenance disagrees with the dataset header")
