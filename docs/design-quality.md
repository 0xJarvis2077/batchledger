# M3: Declarative quality gates and quarantine

## Problem and boundary

An imported batch is immutable evidence, not proof that its records are usable.
This phase gives callers a reproducible quality decision without coercing source
values, mutating input records or requiring catalog access. The ingestion layer
owns parsing bytes; quality owns deciding whether parsed JSON records satisfy a
declared contract. Persistence adapters can save the report and partitions.

## Public API

```python
from batchledger.quality import QualitySpec, validate_records, validate_iter

spec = QualitySpec.from_dict(
    {
        "version": 1,
        "allowed_fields": ["id", "quantity"],
        "min_rows": 1,
        "rules": [
            {"id": "id-required", "kind": "required", "field": "id"},
            {"id": "id-unique", "kind": "unique", "fields": ["id"]},
            {
                "id": "quantity-type",
                "kind": "type",
                "field": "quantity",
                "type": "integer",
            },
            {"id": "quantity-range", "kind": "range", "field": "quantity", "min": 0},
        ],
    }
)
result = validate_records([{"id": "synthetic-1", "quantity": 3}], spec)
assert result.report["passed"]
assert result.accepted == [{"id": "synthetic-1", "quantity": 3}]

with validate_iter(iter(result.accepted), spec) as stream:
    for decision in stream:
        assert decision.accepted
    assert stream.report["complete"]
```

`QualityResult.accepted` and `.rejected` contain detached original records, in
source order. The report is a JSON object. `validate_iter` yields `RowDecision`
with one-based `row_number`, detached `record`, `accepted` and all row `issues`.
Use its context manager when stopping early. A complete report is available only
after the iterator reaches EOF, including the final exhaustion check.

## Configuration and observable semantics

The specification is versioned and rejects unknown options, duplicate rule IDs,
invalid bounds, unsupported patterns and misspelled kinds before processing data.
Rule IDs beginning with `$` are reserved for system observations. Rule order is
preserved in diagnostics. Field names are literal top-level keys, including dots.

* `required`: missing, null and blank strings fail by default. `allow_null` and
  `allow_blank` are explicit booleans. Zero, false and empty containers are present.
* `type`: string, integer, number, boolean, array, object or null. `nullable` is
  explicit. Integers satisfy number, but booleans never satisfy numeric rules.
* `range`: numeric `min` / `max`, with optional `min_exclusive` / `max_exclusive`.
* `length`: nonnegative integer bounds on Unicode character, array or object size.
* `enum`: 1..1000 finite JSON choices. Canonical identity distinguishes true, 1 and
  1.0, avoiding Python's coercive equality. Object key order does not matter.
* `regex`: full-match safe pattern subset; optional `ignore_case`.
* `unique`: ordered `fields` tuple; by default absent/null tuples are skipped.
  `ignore_null=false` includes them, preserving missing versus explicit null.
* `compare`: `field`, `other`, and eq/ne/lt/le/gt/ge. Default `ignore_null=true`
  skips missing/null pairs. Ordering requires two numbers or two strings.

Optional fields are skipped by field-local rules; use a separate required rule
when absence itself should fail. Uniqueness observes **all** input rows, including
rows rejected by another rule: the source's first occurrence is the provenance
anchor, and later duplicates identify its `related_row`.

Severity is `error` or `warning`. Any row error quarantines that row. Warnings do
not. Dataset `min_rows` and `max_rows` use total input row count. `max_errors` is
the allowed number of **row error observations**, not rejected rows; omitted/null
means zero. An explicit error budget may pass a dataset with quarantined rows,
but never moves those rows into the accepted partition. `report.passed` reflects
the count and error-budget gates after complete traversal.

## Design choices

Unique keys use a temporary disk-backed SQLite primary key containing canonical
JSON, rather than an unbounded in-memory set or a collision-prone hash-only key.
The index is local to one traversal, uses a bounded page cache and is removed on
success, source failure and context exit. It cannot be reused accidentally across
independent batches. Values and keys are never copied into diagnostic messages.

Patterns use a finite automaton instead of the backtracking standard-library
regex engine. Supported constructs are literals, dot, escaped punctuation,
`\d`, `\w`, `\s`, character classes/ranges/negation, optional edge anchors and
`?`, `*`, `+`, `{n}`, `{n,m}`. Patterns are at most 256 characters, bounded repeats
at most 64, compiled states at most 2048. Groups, alternation, lookaround,
backreferences, open-ended braces and lazy quantifiers are rejected. Full matching
is proportional to input length times compiled state count. Case-insensitive
matching uses single-character lower/upper variants; it is not locale collation
or Unicode normalization.

The input boundary verifies finite JSON, string object keys, maximum nesting 64,
node and encoded byte limits, and valid UTF-8 before creating a detached snapshot.
Cycles, tuples, arbitrary Python instances and non-finite floats are domain errors.
The report content digest hashes canonical UTF-8 JSON records with one LF each;
it includes every input row and is order-sensitive.

## Resource bounds and failure behavior

Defaults: `max_records=100000`, `max_record_bytes=1048576`,
`max_unique_values=100000`, `max_issues=1000`, `max_field_stats=256`.
The unique cap counts distinct `(rule ID, composite key)` pairs across all unique
rules. Hard-limit exhaustion raises `ValidationError`; no successful partial
report or `QualityResult` is returned. Input exceptions retain their original
type, allowing the adapter to distinguish a failed source from bad data.

The streaming API retains one record, compiled rules, a bounded diagnostic sample
and bounded field summaries. Unique keys use temporary disk. The materialized API
also stores both partitions and is bounded by max_records times max_record_bytes;
this worst-case bound can be large, so use the streaming API for large inputs.
Reports keep exact issue totals even when samples truncate. Dataset gate failures
remain available separately from the sample. Field summaries track the first N
encountered names and expose omitted field-observation counts; they do not imply
complete schema coverage when truncated. Statistics never retain input values.

## Verification and milestone boundary

Run `python3 -m unittest discover -s tests -p 'test_quality_*.py' -v`.
Behavior tests cover strict specifications, scalar rules, pattern syntax and
ambiguous repetition, composite identity, resource caps, source interruption,
context cleanup, complete-report semantics, bounded summaries, deterministic
digests and a synthetic multi-rule quarantine story. The decisive before/after
assertion is that one imported batch can produce independently verifiable accepted
and rejected partitions with stable original-row evidence; the baseline has no
quality API and cannot satisfy it.

The five commits form one requirement: turn imported records into an auditable
quality decision. Configuration, row checks, cross-row indexes, streaming and
materialized delivery are parts of that same capability. README/CLI integration
is owned by the main integration branch to avoid parallel changes to entrypoints.
