"""Durable request admission, inspection and explicit operator transitions."""

from collections.abc import Callable
import re
import time
import uuid

from batchledger.codec import canonical_json, digest, parse_json
from batchledger.errors import ConflictError, ValidationError
from batchledger.pipeline.models import Event, Job, Lease
from batchledger.pipeline.inspection import queue_status
from batchledger.pipeline.leases import LeaseStore
from batchledger.pipeline.plan import PipelinePlan
from batchledger.pipeline.retry import RetryPolicy
from batchledger.pipeline.schema import install
from batchledger.pipeline.state import job_from_row, record_event, require_job
from batchledger.pipeline.validation import positive_integer, timestamp
from batchledger.storage.database import Database


class JobQueue:
    """One connection per owner; separate instances coordinate through SQLite."""

    def __init__(self, database: Database, *, clock: Callable[[], float] = time.time):
        self.database = database
        self.clock = clock
        install(database)
        self._leases = LeaseStore(database)

    def claim(
        self, worker: str, *, now: float | None = None, lease_seconds: float = 60
    ) -> Lease | None:
        return self._leases.claim(worker, self.time(now), lease_seconds)

    def heartbeat(
        self, lease: Lease, *, now: float | None = None, lease_seconds: float = 60
    ) -> Lease:
        return self._leases.heartbeat(lease, self.time(now), lease_seconds)

    def checkpoint(
        self, lease: Lease, step_id: str, result: dict, *, now: float | None = None
    ) -> Job:
        return self._leases.checkpoint(lease, step_id, result, self.time(now))

    def complete(self, lease: Lease, result: dict, *, now: float | None = None) -> Job:
        return self._leases.complete(lease, result, self.time(now))

    def fail(
        self,
        lease: Lease,
        error: str,
        *,
        now: float | None = None,
        retryable: bool = True,
    ) -> Job:
        return self._leases.fail(lease, error, self.time(now), retryable)

    def recover(self, *, now: float | None = None, limit: int = 100) -> int:
        return self._leases.recover(self.time(now), limit)

    def time(self, now: float | None) -> float:
        return timestamp(self.clock() if now is None else now)

    def enqueue(
        self,
        plan: PipelinePlan | dict,
        idempotency_key: str,
        *,
        now: float | None = None,
        retry_policy: RetryPolicy | None = None,
    ) -> Job:
        now = self.time(now)
        if (
            not isinstance(idempotency_key, str)
            or not 1 <= len(idempotency_key) <= 128
            or any(ord(character) < 32 for character in idempotency_key)
        ):
            raise ValidationError(
                "idempotency_key must be a nonempty bounded printable string"
            )
        try:
            idempotency_key.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValidationError("idempotency_key must contain valid Unicode") from exc
        plan = PipelinePlan.from_dict(
            plan.to_dict() if isinstance(plan, PipelinePlan) else plan
        )
        policy = retry_policy or RetryPolicy()
        request_hash = digest({"plan": plan.to_dict(), "retry": policy.to_dict()})
        with self.database.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM pipeline_jobs WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing["request_hash"] != request_hash:
                    raise ConflictError(
                        "idempotency key is already bound to another request"
                    )
                return job_from_row(existing)
            job_id = uuid.uuid4().hex
            connection.execute(
                """INSERT INTO pipeline_jobs
                (id,idempotency_key,request_hash,plan_json,policy_json,state,max_attempts,
                 available_at,created_at,updated_at) VALUES (?,?,?,?,?,'pending',?,?,?,?)""",
                (
                    job_id,
                    idempotency_key,
                    request_hash,
                    canonical_json(plan.to_dict()),
                    canonical_json(policy.to_dict()),
                    policy.max_attempts,
                    now,
                    now,
                    now,
                ),
            )
            record_event(connection, job_id, "enqueued", now)
            return job_from_row(require_job(connection, job_id))

    def get(self, job_id: str) -> Job:
        return job_from_row(require_job(self.database.connection, job_id))

    def status(self, *, now: float | None = None) -> dict:
        """Summarize queue readiness and lease expiry without recovering jobs."""
        return queue_status(self.database, now=self.time(now))

    def list(
        self,
        *,
        state: str | None = None,
        limit: int = 100,
        after: str | None = None,
    ) -> tuple[Job, ...]:
        """Return jobs ordered by creation time and ID, strictly after a job cursor."""
        positive_integer(limit, "limit", 1000)
        return self._list_jobs(state=state, after=after, fetch_limit=limit)

    def list_page(
        self,
        *,
        state: str | None = None,
        limit: int = 100,
        after: str | None = None,
    ) -> tuple[tuple[Job, ...], str | None]:
        """Return at most limit jobs and a cursor only when another job exists.

        The extra lookahead row is internal; both public list methods keep the
        same 1..1000 limit contract. A cursor is independent of the state filter.
        """
        positive_integer(limit, "limit", 1000)
        jobs = self._list_jobs(state=state, after=after, fetch_limit=limit + 1)
        next_after = jobs[limit - 1].id if len(jobs) > limit else None
        return jobs[:limit], next_after

    def _list_jobs(
        self, *, state: str | None, after: str | None, fetch_limit: int
    ) -> tuple[Job, ...]:
        if state not in (None, "pending", "running", "succeeded", "dead", "cancelled"):
            raise ValidationError("unknown pipeline job state")
        query = "SELECT * FROM pipeline_jobs WHERE 1=1"
        parameters: list[str | float | int] = []
        if state is not None:
            query += " AND state=?"
            parameters.append(state)
        if after is not None:
            if not isinstance(after, str) or not re.fullmatch(r"[0-9a-f]{32}", after):
                raise ValidationError(
                    "job cursor must be a 32-character lowercase hex job ID"
                )
            anchor = require_job(self.database.connection, after)
            query += " AND (created_at,id) > (?,?)"
            parameters.extend((anchor["created_at"], anchor["id"]))
        query += " ORDER BY created_at,id LIMIT ?"
        parameters.append(fetch_limit)
        rows = self.database.connection.execute(query, parameters).fetchall()
        return tuple(job_from_row(row) for row in rows)

    def events(
        self, job_id: str, *, after: int = 0, limit: int = 100
    ) -> tuple[Event, ...]:
        self.get(job_id)
        positive_integer(limit, "limit", 1000)
        if type(after) is not int or after < 0:
            raise ValidationError("event cursor must be a nonnegative integer")
        rows = self.database.connection.execute(
            "SELECT * FROM pipeline_events WHERE job_id=? AND id>? ORDER BY id LIMIT ?",
            (job_id, after, limit),
        ).fetchall()
        return tuple(
            Event(row["id"], job_id, row["kind"], row["at"], row["details_json"])
            for row in rows
        )

    def checkpoints(self, job_id: str) -> dict[str, dict]:
        self.get(job_id)
        rows = self.database.connection.execute(
            "SELECT step_id,result_json FROM pipeline_checkpoints WHERE job_id=? ORDER BY step_id",
            (job_id,),
        ).fetchall()
        return {row["step_id"]: parse_json(row["result_json"]) for row in rows}

    def cancel(self, job_id: str, *, now: float | None = None) -> Job:
        now = self.time(now)
        with self.database.transaction() as connection:
            row = require_job(connection, job_id)
            if row["state"] == "succeeded":
                raise ConflictError("completed jobs cannot be cancelled")
            if row["state"] == "cancelled":
                return job_from_row(row)
            connection.execute(
                """UPDATE pipeline_jobs SET state='cancelled',worker=NULL,lease_token=NULL,
                lease_until=NULL,result_json=NULL,updated_at=?,generation=generation+1 WHERE id=?""",
                (now, job_id),
            )
            record_event(connection, job_id, "cancelled", now)
            return job_from_row(require_job(connection, job_id))

    def retry(self, job_id: str, *, now: float | None = None) -> Job:
        """Explicitly reopen a dead job with a fresh attempt budget and saved checkpoints."""
        now = self.time(now)
        with self.database.transaction() as connection:
            row = require_job(connection, job_id)
            if row["state"] != "dead":
                raise ConflictError("only dead jobs can be manually retried")
            connection.execute(
                """UPDATE pipeline_jobs SET state='pending',attempts=0,available_at=?,updated_at=?,
                last_error=NULL,generation=generation+1 WHERE id=?""",
                (now, now, job_id),
            )
            record_event(connection, job_id, "retried", now)
            return job_from_row(require_job(connection, job_id))
