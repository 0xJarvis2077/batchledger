"""Declarative transformations and deterministic replay commands."""

import argparse
from pathlib import Path

from batchledger.input_files import read_json_file
from batchledger.services.transform import (
    preview_transform,
    replay_transform,
    run_transform,
)
from batchledger.storage.catalog import Catalog
from batchledger.transform import TransformPlan


def register(subparsers: argparse._SubParsersAction) -> None:
    transform = subparsers.add_parser(
        "transform", help="derive a dataset with a safe declarative plan"
    )
    transform.add_argument("reference")
    transform.add_argument("name")
    transform.add_argument("plan", type=Path)
    transform.set_defaults(handler=apply_transform)
    preview = subparsers.add_parser(
        "transform-check", help="preview a complete transformation without saving data"
    )
    preview.add_argument("reference")
    preview.add_argument("plan", type=Path)
    preview.add_argument("--sample-limit", type=int, default=5)
    preview.set_defaults(handler=check_transform)
    replay = subparsers.add_parser(
        "replay-transform", help="recompute and verify stored transformation evidence"
    )
    replay.add_argument("reference")
    replay.set_defaults(handler=replay_stored)


def _load_plan(path: Path) -> TransformPlan:
    return TransformPlan.from_dict(
        read_json_file(path, 8 * 1048576, "transform plan exceeds 8 MiB")
    )


def apply_transform(args: argparse.Namespace) -> dict:
    plan = _load_plan(args.plan)
    with Catalog(args.workspace) as catalog:
        return run_transform(catalog, args.reference, args.name, plan)


def check_transform(args: argparse.Namespace) -> dict:
    plan = _load_plan(args.plan)
    with Catalog(args.workspace) as catalog:
        return preview_transform(catalog, args.reference, plan, args.sample_limit)


def replay_stored(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return replay_transform(catalog, args.reference)
