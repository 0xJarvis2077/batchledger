# Architecture and development contract

BatchLedger turns local files into immutable datasets and auditable deliveries.
It targets a single host and a local SQLite database, with concurrent worker
processes. It is not a distributed database or an arbitrary code execution service.

Dependency direction: CLI / pipeline -> services -> storage or pure domain modules.
All records crossing module boundaries are JSON objects with string keys and finite
JSON values. `codec` owns canonical serialization; `errors` owns public categories.
No library module configures logging, reads environment variables, or writes at import.

Planned subsystem ownership:

* `storage`: transactional catalog, immutable dataset rows, provenance and audit.
* `ingest`: streaming local CSV/JSONL/JSON and guarded ZIP intake, limits and profiles.
* `quality`: strict schema parsing, typed checks, uniqueness and quarantine decisions.
* `transform`: explicit operation plans, safe expressions, deterministic lineage.
* `pipeline`: persisted jobs, lease fencing, retry policy, checkpoints and cancellation.
* `delivery`: deterministic exports, manifests, archive verification and inspection.

Pure ingestion/quality/transform APIs consume or yield ordinary record dictionaries.
They must be usable without a database. Persistence integration lives in services.
Use bounded streaming for row-local work; document memory bounds for global checks.

Every feature phase must include success, malformed input and partial-failure tests.
Commit timestamps reflect actual work. No historical activity is claimed. All sample
records are synthetic. Build and core verification must work without third-party
packages; optional development tools may add lint and coverage reporting.
