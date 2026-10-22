"""Independent structural and semantic verification of offline bundles."""

import hashlib
from pathlib import Path
import zipfile
import zlib

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.delivery.csv_view import csv_lines
from batchledger.delivery.manifest import validate_manifest
from batchledger.delivery.options import BundleLimits
from batchledger.delivery.provenance import verify_provenance
from batchledger.delivery.streams import read_jsonl
from batchledger.delivery.zip_safety import (
    inspect_members,
    member_summary,
    small_member,
)


def _json_document(archive: zipfile.ZipFile, name: str, maximum: int) -> dict:
    raw = small_member(archive, name, maximum)
    try:
        value = parse_json(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise IntegrityError(f"{name} must contain a JSON object")
        if canonical_json(value).encode("utf-8") + b"\n" != raw:
            raise IntegrityError(
                f"{name} must contain canonical newline-terminated JSON"
            )
        return value
    except (ValidationError, UnicodeError) as exc:
        raise IntegrityError(f"Invalid JSON document in {name}") from exc


def _verify_csv(archive: zipfile.ZipFile, options: dict, limits: BundleLimits) -> None:
    """Regenerate the declared view to detect semantically altered CSV files."""
    with archive.open("records.jsonl") as source, archive.open("records.csv") as actual:
        expected = csv_lines(
            read_jsonl(source, limits),
            options["csv_columns"],
            options["formula_escape"],
        )
        try:
            for chunk in expected:
                if actual.read(len(chunk)) != chunk:
                    raise IntegrityError(
                        "CSV presentation disagrees with records or export options"
                    )
            if actual.read(1):
                raise IntegrityError("CSV presentation has extra trailing content")
        except ValidationError as exc:
            raise IntegrityError(f"Invalid CSV presentation: {exc}") from exc


def verify_bundle(path: Path, limits: BundleLimits | None = None) -> dict:
    """Verify bytes, record count, provenance, identity and optional CSV offline.

    This establishes internal consistency and corruption detection, not the
    publisher's authenticity. No member is extracted and no workspace is opened.
    """
    path = Path(path)
    limits = BundleLimits() if limits is None else limits
    if not isinstance(limits, BundleLimits):
        raise ValidationError("limits must be a BundleLimits instance")
    if path.is_symlink() or not path.is_file():
        raise NotFoundError("Bundle must be an existing regular file")
    if path.stat().st_size > limits.max_archive_bytes:
        raise IntegrityError("Bundle exceeds archive byte limit")
    try:
        with path.open("rb") as raw:
            with zipfile.ZipFile(raw) as archive:
                members = inspect_members(archive, limits)
                manifest = validate_manifest(
                    _json_document(archive, "manifest.json", limits.max_manifest_bytes),
                    limits,
                )
                expected_members = set(manifest["files"]) | {"manifest.json"}
                if set(members) != expected_members:
                    raise IntegrityError(
                        "ZIP members disagree with manifest export options"
                    )
                total = 0
                for member in sorted(members):
                    summary = member_summary(archive, member, limits.max_member_bytes)
                    total += summary["bytes"]
                    if total > limits.max_total_bytes:
                        raise IntegrityError(
                            "Actual bundle exceeds total expanded byte limit"
                        )
                    if (
                        member != "manifest.json"
                        and summary != manifest["files"][member]
                    ):
                        raise IntegrityError(f"Checksum or size mismatch for {member}")
                provenance = _json_document(
                    archive, "provenance.json", limits.max_manifest_bytes
                )
                verify_provenance(provenance, manifest["dataset"])
                count = 0
                with archive.open("records.jsonl") as records:
                    for _ in read_jsonl(records, limits):
                        count += 1
                if count != manifest["dataset"]["row_count"]:
                    raise IntegrityError(
                        "JSONL row count disagrees with dataset header"
                    )
                if manifest["export"]["csv"]:
                    _verify_csv(archive, manifest["export"], limits)
            raw.seek(0)
            hasher = hashlib.sha256()
            size = 0
            for chunk in iter(lambda: raw.read(1024 * 1024), b""):
                size += len(chunk)
                if size > limits.max_archive_bytes:
                    raise IntegrityError("Bundle grew beyond archive byte limit")
                hasher.update(chunk)
        return {
            "verified": True,
            "format_version": 1,
            "dataset_id": manifest["dataset"]["id"],
            "rows": count,
            "content_hash": manifest["dataset"]["content_hash"],
            "parent_id": manifest["dataset"]["parent_id"],
            "sha256": hasher.hexdigest(),
            "bytes": size,
            "expanded_bytes": total,
            "members": sorted(members),
            "authenticity": "not_authenticated",
        }
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        RuntimeError,
        EOFError,
        zlib.error,
    ) as exc:
        raise IntegrityError(f"Unreadable or damaged ZIP bundle: {exc}") from exc
