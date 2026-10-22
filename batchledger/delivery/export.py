"""Export immutable snapshots without exposing partially written bundles."""

from collections.abc import Iterator
from pathlib import Path
import tempfile

from batchledger.codec import canonical_json
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.storage.catalog import Catalog
from batchledger.storage.identifiers import object_value
from batchledger.delivery.archive import publish_archive, write_archive
from batchledger.delivery.csv_view import csv_lines
from batchledger.delivery.manifest import make_manifest, validate_dataset
from batchledger.delivery.options import BundleLimits, ExportOptions
from batchledger.delivery.provenance import make_provenance
from batchledger.delivery.streams import file_summary, read_jsonl, write_chunks


def export_dataset(
    catalog: Catalog,
    reference: str,
    destination: Path,
    options: ExportOptions | None = None,
    limits: BundleLimits | None = None,
) -> dict:
    """Export a catalog snapshot, pinning aliases once before any record reads.

    A destination must not exist. All spools and the ZIP are privately staged in
    its parent directory; publication is a single no-overwrite filesystem action.
    Export time, source workspace and destination path never enter bundle bytes.
    """
    options = ExportOptions() if options is None else options
    limits = BundleLimits() if limits is None else limits
    if not isinstance(options, ExportOptions) or not isinstance(limits, BundleLimits):
        raise ValidationError("Expected ExportOptions and BundleLimits instances")
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise ConflictError("Delivery destination already exists")
    dataset = validate_dataset(catalog.resolve(reference).to_dict(), limits)
    catalog.datasets.verify(dataset["id"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".batchledger-delivery-", dir=destination.parent
    ) as folder:
        root = Path(folder)
        files: dict[str, Path] = {}
        summaries: dict[str, dict] = {}
        columns: set[str] = set()
        count = 0

        def records() -> Iterator[bytes]:
            nonlocal count
            source = catalog.records(dataset["id"])
            try:
                for record in source:
                    if count >= limits.max_rows:
                        raise ValidationError("Delivery row limit exceeded")
                    object_value(record)
                    encoded = canonical_json(record).encode("utf-8")
                    if len(encoded) > limits.max_record_bytes:
                        raise ValidationError("Delivery record exceeds its byte limit")
                    if options.include_csv:
                        columns.update(record)
                        if len(columns) > limits.max_csv_columns:
                            raise ValidationError("Delivery CSV column limit exceeded")
                        if "" in columns:
                            raise ValidationError(
                                "CSV cannot represent an empty field name"
                            )
                    count += 1
                    yield encoded + b"\n"
            finally:
                close = getattr(source, "close", None)
                if close is not None:
                    close()

        files["records.jsonl"] = root / "records.jsonl"
        summaries["records.jsonl"] = write_chunks(
            files["records.jsonl"], records(), limits.max_member_bytes
        )
        if (
            count != dataset["row_count"]
            or summaries["records.jsonl"]["sha256"] != dataset["content_hash"]
        ):
            raise IntegrityError("Snapshot records disagree with catalog metadata")
        resolved_columns = None
        if options.include_csv:
            resolved_columns = (
                list(options.csv_columns)
                if options.csv_columns is not None
                else sorted(columns)
            )
            if len(resolved_columns) > limits.max_csv_columns:
                raise ValidationError("Delivery CSV column limit exceeded")
            if columns - set(resolved_columns):
                raise ValidationError(
                    "Explicit CSV columns omit fields present in the dataset"
                )
            files["records.csv"] = root / "records.csv"
            with files["records.jsonl"].open("rb") as source:
                summaries["records.csv"] = write_chunks(
                    files["records.csv"],
                    csv_lines(
                        read_jsonl(source, limits),
                        resolved_columns,
                        options.formula_escape,
                    ),
                    limits.max_member_bytes,
                )
        files["provenance.json"] = root / "provenance.json"
        provenance = canonical_json(make_provenance(dataset)).encode("utf-8") + b"\n"
        summaries["provenance.json"] = write_chunks(
            files["provenance.json"], [provenance], limits.max_manifest_bytes
        )
        manifest = make_manifest(
            dataset, summaries, options.to_dict(resolved_columns), limits
        )
        files["manifest.json"] = root / "manifest.json"
        payload = canonical_json(manifest).encode("utf-8") + b"\n"
        write_chunks(files["manifest.json"], [payload], limits.max_manifest_bytes)
        total = sum(path.stat().st_size for path in files.values())
        if total > limits.max_total_bytes:
            raise ValidationError("Delivery total expanded byte limit exceeded")
        archive_path = root / "bundle.zip"
        write_archive(files, archive_path, limits.max_archive_bytes)
        summary = file_summary(archive_path, limits.max_archive_bytes)
        publish_archive(archive_path, destination)
    return {
        "path": str(destination),
        "dataset_id": dataset["id"],
        "rows": count,
        **summary,
        "members": sorted(files),
    }
