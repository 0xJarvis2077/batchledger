"""Catalog command definitions and thin adapters."""

import argparse
from pathlib import Path

from batchledger.errors import ValidationError
from batchledger.input_files import read_json_file
from batchledger.services.backup import verify_backup
from batchledger.storage.backup import backup_catalog, restore_workspace
from batchledger.storage.catalog import Catalog
from batchledger.storage.health import verify_catalog
from batchledger.storage.workspace import Workspace


def register(subparsers: argparse._SubParsersAction) -> None:
    init = subparsers.add_parser("init", help="initialize a workspace")
    init.set_defaults(handler=initialize)
    store = subparsers.add_parser("store", help="store a bounded JSON record array")
    store.add_argument("name")
    store.add_argument("input", type=Path)
    store.add_argument("--parent")
    store.set_defaults(handler=store_records)
    listing = subparsers.add_parser("list", help="list immutable dataset snapshots")
    listing.add_argument("--name")
    listing.add_argument("--after", default="")
    listing.add_argument("--limit", type=int, default=100)
    listing.set_defaults(handler=list_datasets)
    for command, handler, help_text in (
        ("show", show, "show metadata for a dataset or alias"),
        ("lineage", show_lineage, "show dataset ancestry"),
    ):
        parser = subparsers.add_parser(command, help=help_text)
        parser.add_argument("reference")
        parser.set_defaults(handler=handler)
    rows = subparsers.add_parser("rows", help="read a bounded record page")
    rows.add_argument("reference")
    rows.add_argument("--after", type=int, default=-1)
    rows.add_argument("--limit", type=int, default=100)
    rows.set_defaults(handler=read_rows)
    alias = subparsers.add_parser("alias", help="compare-and-swap a named reference")
    alias.add_argument("name")
    alias.add_argument("reference")
    alias.add_argument("--expected-revision", type=int, default=0)
    alias.set_defaults(handler=set_alias)
    aliases = subparsers.add_parser("aliases", help="page aliases in name order")
    aliases.add_argument("--after", default="", help="exclusive alias name cursor")
    aliases.add_argument("--limit", type=int, default=100, help="page size: 1-1000")
    aliases.set_defaults(handler=list_aliases)
    alias_show = subparsers.add_parser(
        "alias-show",
        help="show an alias target and current CAS revision",
        description="Show an alias target and current CAS revision for updates.",
    )
    alias_show.add_argument("name")
    alias_show.set_defaults(handler=show_alias)
    audit = subparsers.add_parser("audit", help="page the local audit log")
    audit.add_argument("--after", type=int, default=0)
    audit.add_argument("--limit", type=int, default=100)
    audit.set_defaults(handler=read_audit)
    summary = subparsers.add_parser("summary", help="show catalog inventory")
    summary.set_defaults(handler=summary_catalog)
    usage = subparsers.add_parser(
        "storage-usage",
        help="report logical dataset payload bytes without deleting data",
        description=(
            "Report logical UTF-8 record and metadata bytes. "
            "This does not estimate disk use or reclaimable space."
        ),
    )
    usage.add_argument("--after", default="", help="exclusive dataset ID cursor")
    usage.add_argument("--limit", type=int, default=100, help="page size: 1-1000")
    usage.set_defaults(handler=report_storage_usage)
    verify = subparsers.add_parser("verify", help="verify all catalog hashes and pages")
    verify.set_defaults(handler=verify_storage)
    backup = subparsers.add_parser(
        "backup", help="create a consistent standalone SQLite snapshot"
    )
    backup.add_argument("destination", type=Path)
    backup.set_defaults(handler=backup_storage)
    restore = subparsers.add_parser(
        "restore", help="restore a snapshot into a new workspace"
    )
    restore.add_argument("snapshot", type=Path)
    restore.add_argument("--sha256")
    restore.set_defaults(handler=restore_storage)
    check_backup = subparsers.add_parser(
        "verify-backup", help="restore and verify a backup in a disposable workspace"
    )
    check_backup.add_argument("snapshot", type=Path)
    check_backup.add_argument("--sha256", help="require the recorded backup SHA-256")
    check_backup.set_defaults(handler=check_backup_storage)


def initialize(args: argparse.Namespace) -> dict:
    workspace = Workspace.initialize(args.workspace)
    return {"workspace": str(workspace.root), "initialized": True}


def store_records(args: argparse.Namespace) -> dict:
    values = read_json_file(
        args.input,
        16 * 1024 * 1024,
        "store accepts at most 16 MiB; use ingest for larger sources",
    )
    if not isinstance(values, list):
        raise ValidationError("store input must be a JSON array of records")
    with Catalog(args.workspace) as catalog:
        parent = catalog.resolve(args.parent).id if args.parent else None
        return catalog.put(args.name, values, parent_id=parent).to_dict()


def list_datasets(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        values = catalog.datasets.list(args.name, args.after, args.limit)
        return {
            "datasets": [item.to_dict() for item in values],
            "next_after": values[-1].id if len(values) == args.limit else None,
        }


def show(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return catalog.resolve(args.reference).to_dict()


def read_rows(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        values = list(catalog.records(args.reference, args.after, args.limit))
        return {
            "records": values,
            "next_after": args.after + len(values)
            if len(values) == args.limit
            else None,
        }


def set_alias(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return catalog.aliases.set(
            args.name, catalog.resolve(args.reference).id, args.expected_revision
        ).to_dict()


def list_aliases(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        values, next_after = catalog.aliases.list_page(
            after=args.after, limit=args.limit
        )
        return {
            "aliases": [item.to_dict() for item in values],
            "next_after": next_after,
        }


def show_alias(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return catalog.aliases.get(args.name).to_dict()


def show_lineage(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return {"lineage": [item.to_dict() for item in catalog.lineage(args.reference)]}


def read_audit(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return {"events": catalog.events(args.after, args.limit)}


def summary_catalog(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return catalog.summary()


def report_storage_usage(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return catalog.usage(after=args.after, limit=args.limit)


def verify_storage(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return verify_catalog(catalog)


def backup_storage(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return backup_catalog(catalog.database, args.destination)


def restore_storage(args: argparse.Namespace) -> dict:
    workspace = restore_workspace(
        args.snapshot, args.workspace, expected_sha256=args.sha256
    )
    return {"workspace": str(workspace.root), "restored": True}


def check_backup_storage(args: argparse.Namespace) -> dict:
    return verify_backup(args.snapshot, expected_sha256=args.sha256)
