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
