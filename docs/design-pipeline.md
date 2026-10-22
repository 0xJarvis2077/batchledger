# Recoverable single-host pipelines

## Contract and scope

A pipeline is a version-one JSON DAG of explicit steps. The accepted shape is
`{version: 1, steps: [{id, kind, depends_on, config}]}`. Every id is unique, dependency
references must exist, and cycles are rejected. Configuration is stored as canonical
JSON so caller mutations cannot change an admitted plan. Bounds cover plan bytes,
step count, dependency edges, nesting, configuration and checkpoint/result bytes.

Handlers are trusted Python callables registered by the embedding application:
`handler(config: dict, inputs: dict[str, dict]) -> dict`. The registry is frozen,
prechecks all plan kinds before executing anything, and never evaluates code or
imports modules named in input data. Inputs contain only direct dependency outputs.
Arguments and returned results are detached JSON snapshots. Outputs should be small
metadata objects such as `{dataset_id: ...}`, not complete data batches.

## Durable state and idempotency

`JobQueue(Database)` installs its own `pipeline_schema` version table and jobs,
checkpoints and events, leaving the catalog migration version untouched. Installation
and lifecycle changes use the catalog's `BEGIN IMMEDIATE` transaction boundary.
One connection belongs to one owner thread; other workers open separate connections
or processes against the same local SQLite database.

An idempotency key binds the canonical plan and retry policy. An identical request
returns the original job, including a completed result. A different request with the
same key raises a conflict. Events are ordered by persistent integer ids and expose
cursor-based reads. They record admission, claim, heartbeat, checkpoint, expiry,
retry, completion and cancellation without embedding entire input batches.

## Fencing and publication

Each claim increments the job generation and attempt and assigns an unpredictable
token. Heartbeat, checkpoint, failure and completion verify token, generation,
worker, attempt, current running state and the database lease deadline in the same
write transaction as their mutation. The exact deadline is already expired. A
backward worker clock is rejected relative to the job's last accepted mutation.
Heartbeat only extends the authoritative database deadline; holding an older Lease
object after a successful heartbeat does not revoke the same valid credentials.

The runner heartbeats between nodes. A single handler must finish within its lease
or arrange a separate application-controlled heartbeat owner. This synchronous
runner does not pretend to preempt arbitrary Python code. Cancelling a job revokes
credentials immediately and clears its mutable final result; a currently executing
handler may finish computation but cannot publish a checkpoint or completion.

All planned nodes must have valid checkpoints before final publication. A completed
checkpoint is immutable; replay of identical output is idempotent and conflicting
output is rejected. Direct dependencies must already be checkpointed. Final runner
results use `{steps: {step_id: result}}`, with the same finite bounded JSON contract.

## Recovery and attempts

Expired leases are moved to a pending retry or dead state, according to the stored
attempt budget. Retry delay is bounded exponential backoff, computed from an
injected timestamp without sleeping. Claim performs a bounded expiry sweep; the
operator can also call `recover`. A fresh worker reads durable successful checkpoints
and skips those nodes. Dead jobs require explicit `retry`, which renews the attempt
budget and generation while preserving successful checkpoints. Cancelled and
completed jobs cannot be implicitly restarted.

Expected validation errors are permanent failures. Other handler exceptions are
retryable within the configured budget. KeyboardInterrupt and process termination
leave the lease recoverable rather than falsely marking a job complete. Lease errors
never let an obsolete worker alter a replacement worker's state.

Computation is **at least once**, not exactly once. A process can crash after creating
an immutable catalog dataset but before checkpointing its identity. Such a snapshot
may temporarily be unreferenced. Retrying the same deterministic dataset creation
reuses its identity. The job's mutable result pointer is protected by lease fencing;
handlers that directly mutate external systems must supply their own idempotency
and publication protocol. This runner makes no distributed transaction claim.

## Verification and operation

`python3 -m unittest discover -s tests -p 'test_pipeline_*.py' -v` exercises real SQLite
connections, simultaneous process claims and admissions, cancellation races, hard
process exits inside a handler and inside an uncommitted database transaction,
restart recovery, bounded retries, lease takeover and catalog output reuse. Tests use
synthetic data and injected clocks; no sleeps, cloud services or credentials are
required. The SQLite backup API includes the queue tables in catalog backups.

For application integration, construct the queue with the catalog Database, register
ingest/quality/transform handlers, and call `Runner(queue, handlers).run_once(worker)`.
A false quality decision should raise ValidationError before any later publication
handler runs. Choose a lease duration longer than the expected longest synchronous
step and use `recover` to inspect or reschedule genuinely abandoned workers.
