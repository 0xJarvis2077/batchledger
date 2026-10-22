"""CLI boundary: stable JSON results and error categories, no hidden workspace."""

import argparse
from pathlib import Path
import sys

from batchledger import __version__
from batchledger.codec import canonical_json
from batchledger.commands import delivery, intake, pipeline, quality, storage, transform
from batchledger.errors import BatchLedgerError

EXIT_CODES = {
    "validation_error": 2,
    "not_found": 3,
    "conflict": 4,
    "integrity_error": 5,
    "lease_error": 6,
}


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="batchledger", description=__doc__)
    result.add_argument("--version", action="version", version=__version__)
    result.add_argument(
        "--workspace",
        type=Path,
        default=Path(".batchledger"),
        help="explicit local directory (default: .batchledger)",
    )
    subparsers = result.add_subparsers(dest="command", required=True)
    storage.register(subparsers)
    intake.register(subparsers)
    quality.register(subparsers)
    transform.register(subparsers)
    pipeline.register(subparsers)
    delivery.register(subparsers)
    return result


def main(argv: list[str] | None = None) -> int:
    """Return stable exit statuses; never mask unexpected programming errors."""
    args = parser().parse_args(argv)
    try:
        value = args.handler(args)
        print(canonical_json(value))
        if getattr(args, "quality_gate", False) and not value["passed"]:
            return 8
        return 0
    except BatchLedgerError as exc:
        print(canonical_json({"error": exc.code, "message": str(exc)}), file=sys.stderr)
        return EXIT_CODES.get(exc.code, 2)
    except (OSError, UnicodeError) as exc:
        print(
            canonical_json({"error": "io_error", "message": str(exc)}), file=sys.stderr
        )
        return 7
    except KeyboardInterrupt:
        print(
            canonical_json(
                {"error": "interrupted", "message": "operation interrupted"}
            ),
            file=sys.stderr,
        )
        return 130
