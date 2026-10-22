# Safe, traceable batch intake

## Problem and boundary

External batch files are not trusted just because they reside on the same machine.
An importer must preserve identifiers, make malformed structure visible, retain a
reproducible source identity, and bound work before exposing records to persistence.
The ingestion package is a pure library: it opens only the supplied path, creates no
database or sidecar files, and yields ordinary finite JSON object dictionaries.

`read_records(Path, ReadOptions())` is the integration boundary. CSV fields remain
strings, including zero-padded codes. JSON and JSONL retain their original JSON
types. All adapter errors inherit the shared `ValidationError` through `IntakeError`;
limit breaches use `IntakeLimitError`. Source and line fields provide actionable
locations without echoing private cell contents.

## Ownership and bounded execution

The returned generator owns its file handles. Exhaustion, parser failure and an
explicit `close()` release them. Consumers that may stop early should use:

```python
from contextlib import closing
from pathlib import Path
from batchledger.ingest import ReadOptions, read_records

with closing(read_records(Path("input.csv"), ReadOptions(max_rows=10000))) as rows:
    for record in rows:
        process(record)
```

File budgets are measured in original bytes and are enforced both before opening
and during reads. Physical-line and field budgets are decoded character counts.
Row limits are inclusive and cause errors rather than truncation. Limits are positive
integers; booleans and unlimited sentinel values are deliberately rejected.

CSV and JSONL stream one bounded record at a time. JSON arrays explicitly have a
separate raw byte budget and are parsed as a bounded document; callers with large
datasets should choose JSONL. No implementation promises constant memory for JSON
arrays or arbitrarily large logical CSV cells.

## CSV and JSON decisions

The CSV parser owns its quoting state rather than changing Python's process-global
`csv.field_size_limit`. This allows simultaneous imports with independent policies.
It supports doubled quotes, quoted delimiters, multiline cells, CRLF/LF/CR line
endings, BOMs and explicit delimiters. Headers must be nonempty and exactly unique;
their spelling and whitespace are retained. Width mismatches, unclosed quotes,
quotes in unquoted fields and text after closing quotes are errors. Blank physical
records require the explicit `skip_blank_lines` option.

JSON records must be objects. Duplicate keys, nonstandard numeric constants,
numeric overflow to infinity, excessive nesting, oversized strings and invalid
Unicode surrogate values are rejected. The top-level array wrapper does not consume
a record's nesting budget. JSONL errors identify physical lines; array validation
uses one-based record ordinals because a record may span arbitrary document lines.

## Archive admission

ZIP input is never extracted. Before constructing `ZipFile`, an end-of-directory
check bounds metadata bytes and advertised member count. Every directory entry is
then checked before any data member is exposed. Admission rejects traversal, absolute
or nonportable paths, control characters, duplicate/casefold/Unicode-normalization
collisions, links, devices, encrypted entries, unsupported compression and inconsistent
directory metadata. ZIP64 and multi-volume archives are outside this bounded contract.

Supported data members are CSV, JSONL/NDJSON and JSON. Harmless other extensions are
ignored only after the same metadata checks. Nested archives are not traversed.
Members are consumed in exact path order, independent of insertion order. Optional
selection matches one exact admitted member; it does not bypass inspection of the
others. Limits apply to each member, total expanded bytes, compression ratio and an
archive-wide row count. Complete consumption verifies member CRCs. Stopping early
does not claim validation of unread content.

## Identity, profiles and schema evidence

`fingerprint` hashes original bytes in chunks and checks file metadata for mutation
during hashing. `inspect_source` adds format and size metadata. These calls are
separate from parsing: callers requiring a transactional snapshot must first own a
stable source copy; no claim of atomic identity-plus-import is made.

`profile_records` stores counts, type frequencies, numeric ranges and text lengths,
without private example values. Distinct values are canonical-JSON SHA-256 identities,
bounded separately for each column. Once capacity is exceeded the report exposes a
lower bound and `distinct_count: null`, never a falsely exact estimate. Total columns
are bounded across heterogeneous records, not merely within each individual row.

`infer_schema` uses actual JSON types and does not guess numeric types from strings.
Missing and null are independent; mixed integer/number evidence generalizes to
number. Output is a suggestion with `rows_observed`, not an enforced quality policy.
Sampling is a caller-visible `itertools.islice` decision rather than hidden truncation.

## Verification

Run `python3 -m unittest discover -s tests -p 'test_ingest_*.py' -v` offline. Tests
cover adapter roundtrips, malformed records, every resource dimension, cancellation,
encoding, archive metadata and CRC corruption, deterministic ordering, profile state
saturation and a generated multi-thousand-row ingestion flow. All inputs are synthetic
and temporary; tests require neither network access nor personal data.
