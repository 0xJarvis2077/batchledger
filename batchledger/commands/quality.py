"""Quality gate evaluation and stored report retrieval."""

import argparse
from pathlib import Path

from batchledger.codec import parse_json
from batchledger.errors import ValidationError
from batchledger.quality import QualitySpec
from batchledger.services.quality import (
    load_quality_report,
    preview_quality,
    run_quality,
)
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
    preview = subparsers.add_parser(
        "quality-check", help="preview a quality gate without creating any artifacts"
    )
    preview.add_argument("reference")
    preview.add_argument("spec", type=Path)
    preview.set_defaults(handler=preview_report, quality_gate=True)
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


def _load_spec(path: Path) -> QualitySpec:
    with path.open("rb") as stream:
        raw = stream.read(1048576 + 1)
    if len(raw) > 1048576:
        raise ValidationError("quality specification exceeds 1 MiB")
    return QualitySpec.from_dict(parse_json(raw.decode("utf-8")))


def check_quality(args: argparse.Namespace) -> dict:
    spec = _load_spec(args.spec)
    with Catalog(args.workspace) as catalog:
        return run_quality(catalog, args.reference, args.name, spec)


def preview_report(args: argparse.Namespace) -> dict:
    spec = _load_spec(args.spec)
    with Catalog(args.workspace) as catalog:
        return preview_quality(catalog, args.reference, spec)


def show_report(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return load_quality_report(catalog, args.reference)


def replay_report(args: argparse.Namespace) -> dict:
    with Catalog(args.workspace) as catalog:
        return replay_quality(catalog, args.reference)
