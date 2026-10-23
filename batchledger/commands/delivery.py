"""Thin CLI adapters for complete exports, offline verification and version diffs."""

import argparse
from pathlib import Path

from batchledger.delivery import (
    BundleLimits,
    DiffLimits,
    ExportOptions,
    JsonlLimits,
    diff_datasets,
    export_dataset,
    export_jsonl,
    verify_bundle,
)
from batchledger.storage import Catalog


def register(subparsers: argparse._SubParsersAction) -> None:
    export = subparsers.add_parser(
        "export", help="create a deterministic no-overwrite delivery bundle"
    )
    export.add_argument("reference")
    export.add_argument("destination", type=Path)
    export.add_argument(
        "--csv",
        action="store_true",
        help="include a CSV presentation beside canonical JSONL",
    )
    export.add_argument(
        "--column",
        action="append",
        help="explicit CSV column order; repeat for each field",
    )
    export.add_argument(
        "--allow-formulas",
        action="store_true",
        help="preserve formula-like strings in CSV; default escapes them",
    )
    export.set_defaults(handler=export_bundle)

    jsonl = subparsers.add_parser(
        "export-jsonl", help="export all records as an atomic no-overwrite JSONL file"
    )
    jsonl.add_argument("reference")
    jsonl.add_argument("destination", type=Path)
    jsonl.add_argument("--max-bytes", type=int)
    jsonl.add_argument("--max-record-bytes", type=int)
    jsonl.add_argument("--max-rows", type=int)
    jsonl.set_defaults(handler=export_records)

    verify = subparsers.add_parser(
        "verify-bundle", help="verify a bundle without opening a workspace"
    )
    verify.add_argument("path", type=Path)
    verify.add_argument(
        "--sha256",
        help="require this recorded 64-character lowercase SHA-256 of the ZIP",
    )
    verify.add_argument("--max-bytes", type=int, help="maximum ZIP file size")
    verify.add_argument(
        "--max-member-bytes", type=int, help="maximum expanded member size"
    )
    verify.add_argument(
        "--max-expanded-bytes", type=int, help="maximum total expanded size"
    )
    verify.add_argument(
        "--max-record-bytes", type=int, help="maximum canonical JSON record size"
    )
    verify.add_argument("--max-rows", type=int, help="maximum data rows")
    verify.set_defaults(handler=check_bundle)

    diff = subparsers.add_parser(
        "diff", help="compare immutable snapshots using unique business keys"
    )
    diff.add_argument("left")
    diff.add_argument("right")
    diff.add_argument(
        "--key",
        action="append",
        required=True,
        help="literal key field; repeat for a composite key",
    )
    diff.add_argument("--sample-limit", type=int, default=20)
    diff.add_argument("--max-rows", type=int)
    diff.add_argument("--max-index-bytes", type=int)
    diff.set_defaults(handler=compare_versions)


def export_bundle(args: argparse.Namespace) -> dict:
    options = ExportOptions(
        include_csv=args.csv,
        csv_columns=None if args.column is None else tuple(args.column),
        formula_escape=not args.allow_formulas,
    )
    with Catalog(args.workspace) as catalog:
        return export_dataset(catalog, args.reference, args.destination, options)


def check_bundle(args: argparse.Namespace) -> dict:
    values = {
        "max_archive_bytes": args.max_bytes,
        "max_member_bytes": args.max_member_bytes,
        "max_total_bytes": args.max_expanded_bytes,
        "max_record_bytes": args.max_record_bytes,
        "max_rows": args.max_rows,
    }
    limits = BundleLimits(
        **{name: value for name, value in values.items() if value is not None}
    )
    return verify_bundle(args.path, limits, expected_sha256=args.sha256)


def export_records(args: argparse.Namespace) -> dict:
    values = {
        "max_bytes": args.max_bytes,
        "max_record_bytes": args.max_record_bytes,
        "max_rows": args.max_rows,
    }
    limits = JsonlLimits(
        **{key: value for key, value in values.items() if value is not None}
    )
    with Catalog(args.workspace) as catalog:
        return export_jsonl(catalog, args.reference, args.destination, limits)


def compare_versions(args: argparse.Namespace) -> dict:
    values = {"max_rows": args.max_rows, "max_index_bytes": args.max_index_bytes}
    limits = DiffLimits(
        **{name: value for name, value in values.items() if value is not None}
    )
    with Catalog(args.workspace) as catalog:
        return diff_datasets(
            catalog, args.left, args.right, args.key, args.sample_limit, limits
        )
