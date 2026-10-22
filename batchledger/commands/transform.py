"""Declarative transformations and deterministic replay commands."""

import argparse
from pathlib import Path

from batchledger.codec import parse_json
from batchledger.errors import ValidationError
from batchledger.services.transform import replay_transform, run_transform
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
    replay = subparsers.add_parser(
        "replay-transform", help="recompute and verify stored transformation evidence"
    )
    replay.add_argument("reference")
    replay.set_defaults(handler=replay_stored)


def apply_transform(args: argparse.Namespace) -> dict:
    if args.plan.stat().st_size > 8 * 1048576:
        raise ValidationError("transform plan exceeds 8 MiB")
    plan = TransformPlan.from_dict(parse_json(args.plan.read_text(encoding="utf-8")))
    with Catalog(args.workspace) as catalog:
        return run_transform(catalog, args.reference, args.name, plan)


def replay_stored(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return replay_transform(catalog, args.reference)
