# M1: durable local catalog

## Goal

Local batch processing needs an explicit workspace and a stable snapshot identity
before readers or transformations can publish useful results. A partial import
must never be mistaken for a complete batch. A human-facing latest name must not
silently overwrite a colleague's update.

## Decisions

SQLite owns both record payloads and catalog metadata. We considered writing
JSONL objects beside the database, but that introduces a cross-resource commit
problem before a recovery protocol exists. Keeping the first version transactional
trades SQLite storage overhead for atomic visibility. WAL permits concurrent
readers; BEGIN IMMEDIATE serializes writers with a bounded busy timeout.

Dataset creation streams canonical UTF-8 records into a transaction-local staging
identity. After the full stream is consumed, its SHA-256, semantic metadata, label
and parent determine the immutable identifier. Identical retries return the same
snapshot and do not duplicate the audit event. Records are not collected in memory.
Each record and dataset also has independently verifiable hashes.

Aliases are separate mutable resources. Creation requires expected revision zero;
updates require the observed revision. A stale update fails without touching the
alias or emitting an event. Lineage is a single parent chain in this version; joins
will record additional inputs in transformation metadata rather than claiming
full multi-parent traversal support.

The local hash-linked audit trail detects inconsistent edits and missing interior
events. It is not a cryptographic signature against a malicious database owner.
Online backup uses SQLite's backup API so committed WAL pages are included. Restore
publishes only a checked copy to a fresh destination; it never overwrites a live
workspace. Backup files are local plaintext and need the same protection as inputs.

## Verification

`python3 -m unittest discover -s tests -q` exercises atomic source failure,
KeyboardInterrupt, a subprocess exiting during a transaction, concurrent duplicate
imports, stale alias updates, finite JSON, structural corruption and backup restore.
The final CLI tests demonstrate create/store/query/verify from an empty directory.
At the baseline these commands do not exist; at M1 they persist and reopen records.

## Bounds

One catalog connection belongs to one owner thread. Each process or worker opens
its own. Dataset scans use an independent read connection; consumers should close
a partially consumed iterator promptly. Dataset size, row bytes and metadata bytes
are bounded by explicit workspace settings. Filesystem permissions belong to the
operator; this is a local tool rather than a multi-tenant authorization service.
