"""Quality gate evaluation and stored report retrieval."""

import argparse
from pathlib import Path

from batchledger.codec import parse_json
from batchledger.errors import ValidationError
from batchledger.quality import QualitySpec
from batchledger.services.quality import load_quality_report, run_quality
from batchledger.services.quality_replay import replay_quality
from batchledger.storage.catalog import Catalog


def register(subparsers: argparse._SubParsersAction) -> None:
    quality = subparsers.add_parser(
        "quality", help="check records, persist quarantine, and return gate status"
    )
    quality.add_argument("reference")
    quality.add_argument("name")
    quality.add_argument("spec", type=Path)
    quality.set_defaults(handler=check_quality, quality_gate=True)
    report = subparsers.add_parser(
        "quality-report", help="read a stored complete quality report"
    )
    report.add_argument("reference")
    report.set_defaults(handler=show_report)
    replay = subparsers.add_parser(
        "replay-quality", help="recompute a quality receipt and verify all evidence"
    )
    replay.add_argument("reference")
    replay.set_defaults(handler=replay_report)


def check_quality(args: argparse.Namespace) -> dict:
    if args.spec.stat().st_size > 1048576:
        raise ValidationError("quality specification exceeds 1 MiB")
    spec = QualitySpec.from_dict(parse_json(args.spec.read_text(encoding="utf-8")))
    with Catalog(args.workspace) as catalog:
        return run_quality(catalog, args.reference, args.name, spec)


def show_report(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return load_quality_report(catalog, args.reference)


def replay_report(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return replay_quality(catalog, args.reference)
