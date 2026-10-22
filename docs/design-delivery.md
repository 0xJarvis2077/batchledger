# M6: Verifiable delivery bundles and version differences

## Goal and predecessor

After a pipeline publishes an immutable dataset, another operator needs its data,
semantic provenance and integrity evidence without access to the workspace. They
also need to explain what changed from the previous dataset using stable business
keys. This phase exports existing snapshots; it never changes source datasets,
aliases, pipeline jobs or their audit history.

## APIs and commands

```python
from pathlib import Path
from batchledger.delivery import (
    ExportOptions,
    export_dataset,
    verify_bundle,
    diff_datasets,
)

result = export_dataset(
    catalog, dataset_id, Path("delivery.zip"), ExportOptions(include_csv=True)
)
assert verify_bundle(Path("delivery.zip"))["dataset_id"] == dataset_id
changes = diff_datasets(catalog, previous_id, dataset_id, keys=["id"])
```

The command adapter `batchledger.commands.delivery.register` exposes:

```sh
python3 -m batchledger --workspace ./workspace export snapshot-id delivery.zip --csv
python3 -m batchledger verify-bundle delivery.zip
python3 -m batchledger --workspace ./workspace diff old-id new-id --key id --sample-limit 20
```

`--column` repeats to define CSV order. `--allow-formulas` disables the default
formula neutralization. `verify-bundle` has expanded-byte, member, archive, row
and record limits and never opens the `--workspace` path. `diff --key` may repeat
for composite keys; it exposes row/index limits and a counts-only sample limit 0.

## Bundle contract

Version 1 contains exactly `manifest.json`, `provenance.json`, `records.jsonl`
and optionally `records.csv`. Metadata is canonical UTF-8 JSON followed by one
LF. Data is one canonical JSON object per LF-terminated line. The JSONL member's
SHA-256 is the dataset content hash. Row count, metadata, name and parent are
cross-checked with the dataset identity formula owned by storage. Provenance
duplicates semantic header fields deliberately, allowing independent consumers
to detect a mismatched provenance file.

ZIP members are sorted and have fixed 1980 timestamps, regular-file mode 0644,
empty comments and ZIP_STORED compression. Storing bytes avoids zlib-version
differences in compressed output. The same snapshot and options produce identical
archive bytes regardless of export time, current alias value after resolution or
destination path. Source creation time is included because it belongs to the
immutable snapshot; export time is not. Workspace paths are never embedded.

Export first verifies catalog integrity, then streams and hashes records again
while spooling them. It discovers CSV columns across the entire bounded batch,
sorts the resulting names unless an explicit order is supplied, and rejects
unrepresented source fields rather than silently dropping them. Private staging
files live beside the target. The ZIP is flushed and fsynced before a hard-link
creation publishes it. Existing files, dangling symlinks and concurrent winners
are never replaced. A failure before publication leaves no target or staging
directory. The filesystem must support same-directory hard links.

CSV is a presentation view, not a reversible typed format: missing and null
become empty cells, booleans use lowercase JSON spellings, nested arrays/objects
use canonical JSON. Strings beginning with =, +, -, @ or leading tab/newline/CR
are prefixed with an apostrophe by default; leading whitespace before formula
prefixes is inspected too. Headers receive the same treatment. Numeric negative
values remain numeric. The manifest records the exact columns and escape policy;
JSONL always preserves the originals.
If escaping would merge distinct field names into an identical CSV header, export
and verification reject the ambiguous view. Rename those fields explicitly or use
the authoritative JSONL representation; the default formula protection stays on.

## Independent verification and threat boundary

Before constructing Python ZIP entry objects, verification reads the bounded EOCD
tail and scans at most four central-directory headers. Declared and actual entry
counts, metadata sizes, offsets and fixed member names must agree. Multipart,
ZIP64 and prefixed archives are outside the version-one delivery contract.
Verification then opens the ZIP without extracting members. It rejects unsupported
names, duplicates, symlinks/devices/directories, encrypted files, unsupported
compression methods, oversized declarations and excessive compression ratios
before reading member contents. It then hashes actual expanded bytes, verifies
sizes, parses strict canonical metadata, checks provenance and recomputes JSONL
row count. CSV is regenerated from JSONL and compared byte for byte, preventing a
changed CSV from being accepted merely because its manifest checksum was updated.

The source is first copied to a bounded private temporary file while its SHA-256
is computed. Every subsequent verification pass reads that stable copy, so in-place
changes to the source cannot pair an old dataset identity with a new file hash.
Temporary disk use is bounded by the archive byte limit and the copy is closed on
success, failure or interruption. The result identifies the verified snapshot;
it does not claim that the source path remains unchanged afterward.
No root workspace, network call or credential is needed. The result
explicitly says `authenticity: not_authenticated`: integrity hashes cannot prove
who authored a coherently rewritten bundle. Parent IDs are validated references;
the parent dataset is not embedded or independently reconstructed by this format.

Default bundle limits: archive/member 512 MiB, total expanded 768 MiB, metadata
and individual record 1 MiB, rows 1,000,000, compression ratio 1000, CSV columns
1024. Limits are checked against both ZIP declarations and actual processing.
The verifier permits STORED and DEFLATED bundles, although this exporter always
uses STORED. It does not execute any content or follow any path from the manifest.

## Version comparison

`diff_datasets` pins both dataset references and loads canonical records into
temporary SQLite tables, using the canonical JSON array of requested key values
as a primary key. This keeps true, 1, 1.0, null and strings distinct. Missing keys
or duplicate keys abort the comparison; choosing an arbitrary duplicate would
make business changes depend on source ordering. Nested key objects use canonical
key order, and dotted field names remain literal top-level names.

SQLite computes exact added/removed/changed/unchanged counts. Samples are sorted
lexically by canonical key, capped per category and further bounded by a global
sample byte limit. Counts remain exact when samples are omitted. Changed samples
include before, after and changed_fields, distinguishing absent fields from null.
Temporary indexes are removed after successful work and failures.

Default diff limits: 1,000,000 rows per side, record 1 MiB, key 64 KiB, cumulative
logical key+record bytes 512 MiB and total sample bytes 1 MiB. SQLite overhead is
additional disk usage; page cache is bounded to 2 MiB. The default sample count is
20 per category and the public maximum is 1000. This is an offline single-host
comparison; external sorting and disk quota enforcement are future work.

## Verification and development record

Run `python3 -m unittest discover -s tests -p 'test_delivery_*.py' -v`. Tests cover
manifest schema, CSV quoting/formulas, reproducible bytes, no-overwrite races,
partial-write cleanup, header/hash/count/identity cross-checks, hostile ZIP
metadata, corrupt CRC/truncated archives, recomputed-checksum tampering, finite
diff samples, duplicate business keys and complete command adapter flows.

The before/after milestone assertion is that a catalog snapshot can leave its
workspace in a deterministic bundle and be independently verified, and that two
snapshots can be compared by strict composite keys. Earlier milestones provide
immutable data but do not implement these outward delivery contracts. All commits
in this phase implement, verify or harden that one delivery requirement.
