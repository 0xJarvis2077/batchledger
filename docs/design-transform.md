# Deterministic transformations

The transform boundary accepts JSON records and a versioned JSON plan. It does not
read files, resolve imports, run Python expressions or mutate a catalog. This makes
the same plan usable directly, in a pipeline worker, and in an offline verifier.

Plan version 1 uses `operations`, `max_rows` (default 100000) and `max_bytes`
(default 64 MiB). Configuration is validated before records are consumed and is
stored canonically so later caller mutation cannot alter a run. Unknown options are
errors. Field names are literal top-level names, including names containing dots.

Projection supports select, drop, simultaneous rename and defaults. Missing fields
fail unless an operation explicitly requests `missing: ignore`. Rename never
silently overwrites another field. Defaults distinguish missing fields from null;
`on_null: true` is an explicit opt-in.

The materialized API is all-or-error. The iterator API can yield before discovering
a bad later row, so callers needing atomic visibility must stage its output. Both
input size and output size are bounded. No original object is returned by reference.

Development evidence: the first increment verifies strict plans, projections,
deep-copy isolation and byte/row budgets with standard-library unittest tests.

## Explicit normalization

`text` supports strip/lower/upper/casefold and literal replace. It does not run
regular expressions. `cast` supports integer, number, boolean, string, date,
timezone-aware datetime and parsed JSON. Booleans never count as numbers, floats
are not truncated into integers, and whitespace must be removed explicitly.
Null is preserved by default; bad values become null only with `on_error: null`.
Both operations may write a named target; replacing another existing field needs
`overwrite: true`. A missing source always fails, even under a null-on-error policy.
Parsed JSON is checked at the cast boundary for valid Unicode and record nesting;
these failures therefore obey `on_error: null`, even when a later operation drops
the converted field. Literal replacement counts actual non-overlapping matches and
canonical JSON/UTF-8 growth before allocating the expanded string. It reserves the
rest of the record, the target key and earlier output rows against the same budget.
Expression concatenation likewise checks its expanded byte count before joining.

## Expressions and filtering

`derive` writes a field from an explicit JSON expression tree; `filter` retains rows
whose `where` expression evaluates to a boolean. Operators include field/literal,
arithmetic, comparisons, boolean combinations, conditional, concat and coalesce.
`exists` checks field presence and `is_null` checks the value. There is no eval,
attribute traversal, import, file access or environment access. Configuration trees
are limited to 16 nested levels and 256 nodes. Conditional, boolean and coalesce
operators short-circuit. Equality compares canonical JSON, so `true`, `1` and `1.0`
are distinct values; numeric ordering permits integer/float comparison.

## Global operations

`sort`, `dedupe`, `group` and `lookup` use the materialized API and are rejected by
the streaming API before input consumption. Every intermediate is subject to the
plan budgets. Sorting is stable and places null independently of direction;
remaining categories are boolean, number, string. Dedupe retains the first key's
position, picks first/last data according to policy, and merges source identities.
Group results use canonical key order. `count` counts rows; field aggregations
ignore nulls but reject missing fields. An empty global group produces count/sum 0
and mean/min/max null. Keyed groups of an empty input produce no rows.

Lookup supports only many-to-one joins against at most 10000 inline records.
Duplicate right-side keys fail during plan validation. Left joins insert null for
unmatched selected columns; inner joins drop unmatched rows. The plan fingerprint
includes reference records, so changing enrichment data changes the plan identity.

## Receipts and replay

The materialized result contains `records` and a versioned `lineage` object.
Receipts include plan digest, input/output count and digest, output byte size,
per-stage receipts and output-to-source row mappings. Hashes are SHA-256 of
canonical UTF-8 JSON records followed by newline, preserving record order.
Grouping and deduplication merge provenance; filtering drops it. Empty global
aggregates have no source row identities. No timestamps enter content identity.

`verify_result(result, plan=None)` detects internal inconsistency, changed output
bytes, broken receipt chains, invalid source locations and mismatched plans. A
self-consistent receipt is not a signature and does not prove who produced it.
`replay_result(input_records, plan, expected_result)` executes the plan again and
requires exactly equal records and lineage, including filtered-out input identity.
The final stage byte count must also match the actual output receipt. Persistent
replay verifies the input, output, plan and lineage dataset identities and record
hashes before replay, cross-checks their declared parent/plan references, and reads
exactly one ordered summary followed by the declared stages and output mappings.

## Resource and compatibility decisions

Plans are capped at 8 MiB and 100 operations. Lookup reference rows are capped at
10000; JSON nesting is capped at 64 levels. `max_bytes` measures canonical UTF-8
record bytes, not Python heap usage; object overhead and row lineage add memory.
Materialized execution may retain input and output batches simultaneously. These
limits bound data volume but are not a hard process RSS quota. Use smaller limits
for wide data and process isolation when a strict operating-system limit is needed.
Streaming plans retain only a row, their static config and counters. They still
enforce total input and output byte limits, and can yield before a late error.

Validation runs include strict configuration boundaries, Unicode and nesting,
generator failure, 2000-row grouped reconciliation, mutable-input isolation,
deterministic replay and a complete import-like normalization-to-delivery dataset.
README integration and CLI command exposure are owned by the parent milestone
integration, so this feature branch intentionally changes only its design document.
