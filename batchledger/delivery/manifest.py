"""Closed version-one bundle schema and dataset identity cross-checks."""

from datetime import datetime
from typing import Any

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage.datasets import dataset_identity
from batchledger.storage.identifiers import content_id, integer, name, object_value
from batchledger.delivery.csv_view import csv_headers
from batchledger.delivery.options import BundleLimits

REQUIRED_MEMBERS = frozenset({"manifest.json", "records.jsonl", "provenance.json"})
OPTIONAL_MEMBERS = frozenset({"records.csv"})
DATASET_KEYS = frozenset(
    {"id", "name", "created_at", "row_count", "content_hash", "metadata", "parent_id"}
)


def exact_keys(value: Any, keys: set[str] | frozenset[str], label: str) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise IntegrityError(f"{label} must contain exactly {sorted(keys)}")
    return value


def validate_dataset(value: Any, limits: BundleLimits) -> dict:
    """Check identity, types and bounded metadata independently of any workspace."""
    data = exact_keys(value, DATASET_KEYS, "dataset header")
    try:
        content_id(data["id"])
        content_id(data["content_hash"])
        name(data["name"], "dataset name")
        integer(data["row_count"], "row_count", 0, limits.max_rows)
        object_value(data["metadata"], "dataset metadata")
        if data["parent_id"] is not None:
            content_id(data["parent_id"])
        if data["parent_id"] == data["id"]:
            raise IntegrityError("A dataset cannot be its own parent")
        created = data["created_at"]
        if not isinstance(created, str) or len(created) > 64:
            raise IntegrityError("created_at must be a timezone-aware ISO timestamp")
        parsed = datetime.fromisoformat(created.replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise IntegrityError("created_at requires a timezone")
        expected = dataset_identity(
            data["name"], data["content_hash"], data["metadata"], data["parent_id"]
        )
        if expected != data["id"]:
            raise IntegrityError(
                "Dataset identity does not match name/content/metadata/parent"
            )
        encoded = canonical_json(data)
        if len(encoded.encode("utf-8")) > limits.max_manifest_bytes:
            raise IntegrityError("Dataset header exceeds metadata byte limit")
        return parse_json(encoded)
    except (ValidationError, ValueError, UnicodeError) as exc:
        raise IntegrityError(f"Invalid dataset header: {exc}") from exc


def validate_export(value: Any, limits: BundleLimits) -> dict:
    data = exact_keys(value, {"csv", "csv_columns", "formula_escape"}, "export options")
    if type(data["csv"]) is not bool or type(data["formula_escape"]) is not bool:
        raise IntegrityError("CSV export flags must be booleans")
    columns = data["csv_columns"]
    if not data["csv"]:
        if columns is not None:
            raise IntegrityError("CSV columns must be null when CSV is disabled")
    elif not isinstance(columns, list) or len(columns) > limits.max_csv_columns:
        raise IntegrityError("CSV columns must be a bounded array")
    elif any(not isinstance(column, str) or not column for column in columns):
        raise IntegrityError("CSV columns must contain nonempty string names")
    elif len(set(columns)) != len(columns):
        raise IntegrityError("CSV columns must not contain duplicates")
    if data["csv"]:
        try:
            csv_headers(columns, data["formula_escape"])
        except ValidationError as exc:
            raise IntegrityError(str(exc)) from exc
    return data


def validate_manifest(value: Any, limits: BundleLimits | None = None) -> dict:
    """Reject unknown/missing members and recompute the embedded dataset identity."""
    limits = limits or BundleLimits()
    data = exact_keys(
        value, {"format", "version", "dataset", "files", "export"}, "manifest"
    )
    if (
        data["format"] != "batchledger.bundle"
        or type(data["version"]) is not int
        or data["version"] != 1
    ):
        raise IntegrityError("Unsupported bundle format or version")
    dataset = validate_dataset(data["dataset"], limits)
    options = validate_export(data["export"], limits)
    required_files = {"records.jsonl", "provenance.json"}
    if options["csv"]:
        required_files.add("records.csv")
    files = exact_keys(data["files"], required_files, "manifest files")
    total = 0
    for member, info in files.items():
        exact_keys(info, {"sha256", "bytes"}, f"file {member}")
        try:
            content_id(info["sha256"])
            integer(info["bytes"], "member bytes", 0, limits.max_member_bytes)
        except ValidationError as exc:
            raise IntegrityError(str(exc)) from exc
        total += info["bytes"]
    if total > limits.max_total_bytes:
        raise IntegrityError("Manifest exceeds total expanded byte limit")
    if files["records.jsonl"]["sha256"] != dataset["content_hash"]:
        raise IntegrityError("Records checksum and dataset content hash disagree")
    try:
        return parse_json(canonical_json(data))
    except (ValidationError, UnicodeError) as exc:
        raise IntegrityError("Manifest is not finite JSON") from exc


def make_manifest(
    dataset: dict, files: dict, options: dict, limits: BundleLimits
) -> dict:
    return validate_manifest(
        {
            "format": "batchledger.bundle",
            "version": 1,
            "dataset": dataset,
            "files": files,
            "export": options,
        },
        limits,
    )
