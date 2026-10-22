# BatchLedger

An offline-first batch data workbench for reproducible CSV/JSONL intake,
declarative quality gates, deterministic transformations, and verifiable delivery.
Python 3.11+ with SQLite support is the only runtime prerequisite. No network,
database server, credentials, or package downloads are needed to run or build.

## Baseline commands

```sh
python3 -m batchledger --version
python3 -m unittest discover -s tests -v
python3 tools/build.py
python3 dist/batchledger.pyz --version
```

This repository is being developed from a runnable baseline. Feature milestones
add a durable local catalog, safe ingestion, quality gates, transformations,
recoverable pipelines, and delivery verification in that order. Each phase includes
behavior tests and its design tradeoffs in `docs/`.

## Development

All core code and tests use the Python standard library. Tests use temporary
directories and synthetic records; they never read production data or the home
directory. `tools/build.py` creates a deterministic executable ZIP containing only
the application package. See `docs/architecture.md` for module ownership.
