"""Source intake, profile and inferred schema commands."""

import argparse
from pathlib import Path

from batchledger.ingest import ReadOptions, infer_schema, profile_records
from batchledger.services.intake import import_source
from batchledger.storage.catalog import Catalog


def register(subparsers: argparse._SubParsersAction) -> None:
    ingest = subparsers.add_parser(
        "ingest", help="import a checked CSV/JSONL/JSON/ZIP snapshot"
    )
    ingest.add_argument("name")
    ingest.add_argument("source", type=Path)
    ingest.add_argument("--format", choices=("csv", "jsonl", "json", "zip"))
    ingest.add_argument(
        "--sha256",
        help="require the original file bytes to match this lowercase SHA-256",
    )
    ingest.add_argument("--encoding", default="utf-8-sig")
    ingest.add_argument("--delimiter", default=",")
    ingest.add_argument("--max-rows", type=int, default=1000000)
    ingest.add_argument("--max-file-bytes", type=int, default=64 * 1024 * 1024)
    ingest.add_argument("--member")
    ingest.add_argument("--skip-blank-lines", action="store_true")
    ingest.set_defaults(handler=ingest_source)
    profile = subparsers.add_parser("profile", help="profile one immutable dataset")
    profile.add_argument("reference")
    profile.set_defaults(handler=show_profile)
    schema = subparsers.add_parser(
        "infer-schema", help="infer descriptive types without coercion"
    )
    schema.add_argument("reference")
    schema.set_defaults(handler=show_schema)


def ingest_source(args: argparse.Namespace) -> dict:
    options = ReadOptions(
        format=args.format,
        encoding=args.encoding,
        delimiter=args.delimiter,
        max_rows=args.max_rows,
        max_file_bytes=args.max_file_bytes,
        archive_member=args.member,
        skip_blank_lines=args.skip_blank_lines,
    )
    with Catalog(args.workspace) as catalog:
        return import_source(
            catalog, args.name, args.source, options, expected_sha256=args.sha256
        ).to_dict()


def show_profile(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return profile_records(catalog.records(args.reference)).to_dict()


def show_schema(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return infer_schema(catalog.records(args.reference)).to_dict()
