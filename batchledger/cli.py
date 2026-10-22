"""Command-line entrypoint; feature commands are added with their owners."""

import argparse

from batchledger import __version__


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return a process exit status."""
    parser = argparse.ArgumentParser(prog="batchledger", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.parse_args(argv)
    parser.print_help()
    return 0
