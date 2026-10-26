"""Transactional lease fencing, checkpoint publication and retry recovery."""

import sqlite3
import uuid

from batchledger.codec import parse_json
from batchledger.errors import ConflictError, LeaseError, NotFoundError, ValidationError
from batchledger.pipeline.models import Job, Lease
from batchledger.pipeline.plan import PipelinePlan
from batchledger.pipeline.retry import RetryPolicy
from batchledger.pipeline.state import job_from_row, record_event, require_job
from batchledger.pipeline.validation import (
    identifier,
    json_object,
    positive_integer,
    timestamp,
)
from batchledger.storage.database import Database


def lease_duration(value: float) -> float:
    result = timestamp(value)
    if not 0 < result <= 3600:
        raise ValidationError(
            "lease_seconds must be greater than zero and at most 3600"
        )
    return result


def fenced_row(connection: sqlite3.Connection, lease: Lease, now: float) -> sqlite3.Row:
    if not isinstance(lease, Lease):
        raise ValidationError("a Lease credential is required")
    try:
        row = require_job(connection, lease.job_id)
    except NotFoundError as exc:
        raise LeaseError("lease no longer identifies a live job") from exc
    if (
        row["state"] != "running"
        or row["lease_token"] != lease.token
        or row["generation"] != lease.generation
        or row["worker"] != lease.worker
        or row["attempts"] != lease.attempt
        or row["lease_until"] <= now
        or row["updated_at"] > now
    ):
        raise LeaseError("lease is expired, revoked, superseded, or uses a stale clock")
    return row


def lease_from_row(row: sqlite3.Row) -> Lease:
    return Lease(
        row["id"],
        row["worker"],
        row["lease_token"],
        row["generation"],
        row["lease_until"],
        row["attempts"],
        PipelinePlan.from_dict(parse_json(row["plan_json"])),
    )


def transition_failed(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    error: str,
    now: float,
    retryable: bool,
) -> None:
    policy = RetryPolicy(**parse_json(row["policy_json"]))
    next_available = policy.next_available_at(
        row["attempts"], now=now, retryable=retryable
    )
    retry = next_available is not None
    state = "pending" if retry else "dead"
    available = now if next_available is None else next_available
    connection.execute(
        """UPDATE pipeline_jobs SET state=?,available_at=?,updated_at=?,last_error=?,
        worker=NULL,lease_token=NULL,lease_until=NULL,result_json=NULL WHERE id=?""",
        (state, available, now, error, row["id"]),
    )
    record_event(
        connection,
        row["id"],
        "retry_scheduled" if retry else "dead",
        now,
        {"attempt": row["attempts"], "available_at": available, "error": error},
    )


class LeaseStore:
    """All mutations hold BEGIN IMMEDIATE through fence checks and publication."""

    def __init__(self, database: Database):
        self.database = database

    def _recover(self, connection: sqlite3.Connection, now: float, limit: int) -> int:
        rows = connection.execute(
            "SELECT * FROM pipeline_jobs WHERE state='running' AND lease_until<=? ORDER BY lease_until,id LIMIT ?",
            (now, limit),
        ).fetchall()
        for row in rows:
            record_event(
                connection,
                row["id"],
                "lease_expired",
                now,
                {"generation": row["generation"]},
            )
            transition_failed(connection, row, "worker lease expired", now, True)
        return len(rows)

    def recover(self, now: float, limit: int) -> int:
        positive_integer(limit, "limit", 1000)
        with self.database.transaction() as connection:
            return self._recover(connection, now, limit)

    def claim(self, worker: str, now: float, seconds: float) -> Lease | None:
        identifier(worker, "worker")
        seconds = lease_duration(seconds)
        with self.database.transaction() as connection:
            self._recover(connection, now, 100)
            row = connection.execute(
                "SELECT * FROM pipeline_jobs WHERE state='pending' AND available_at<=? ORDER BY available_at,created_at,id LIMIT 1",
                (now,),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                """UPDATE pipeline_jobs SET state='running',worker=?,lease_token=?,lease_until=?,
                attempts=attempts+1,generation=generation+1,updated_at=? WHERE id=?""",
                (worker, uuid.uuid4().hex, now + seconds, now, row["id"]),
            )
            claimed = require_job(connection, row["id"])
            record_event(
                connection,
                row["id"],
                "claimed",
                now,
                {
                    "worker": worker,
                    "generation": claimed["generation"],
                    "attempt": claimed["attempts"],
                },
            )
            return lease_from_row(claimed)

    def heartbeat(self, lease: Lease, now: float, seconds: float) -> Lease:
        seconds = lease_duration(seconds)
        with self.database.transaction() as connection:
            row = fenced_row(connection, lease, now)
            expires = max(row["lease_until"], now + seconds)
            connection.execute(
                "UPDATE pipeline_jobs SET lease_until=?,updated_at=? WHERE id=?",
                (expires, now, lease.job_id),
            )
            record_event(
                connection,
                lease.job_id,
                "heartbeat",
                now,
                {"generation": lease.generation, "expires_at": expires},
            )
            return lease_from_row(require_job(connection, lease.job_id))

    def checkpoint(self, lease: Lease, step_id: str, result: dict, now: float) -> Job:
        encoded = json_object(result, "checkpoint result")
        with self.database.transaction() as connection:
            row = fenced_row(connection, lease, now)
            plan = PipelinePlan.from_dict(parse_json(row["plan_json"]))
            step = plan.step(step_id)
            existing = connection.execute(
                "SELECT result_json FROM pipeline_checkpoints WHERE job_id=? AND step_id=?",
                (lease.job_id, step_id),
            ).fetchone()
            if existing is not None:
                if existing["result_json"] != encoded:
                    raise ConflictError("completed step result is immutable")
                return job_from_row(row)
            done = {
                item["step_id"]
                for item in connection.execute(
                    "SELECT step_id FROM pipeline_checkpoints WHERE job_id=?",
                    (lease.job_id,),
                )
            }
            if not set(step.depends_on) <= done:
                raise ConflictError("step dependencies have not been checkpointed")
            connection.execute(
                "INSERT INTO pipeline_checkpoints(job_id,step_id,result_json,generation,completed_at) VALUES (?,?,?,?,?)",
                (lease.job_id, step_id, encoded, lease.generation, now),
            )
            connection.execute(
                "UPDATE pipeline_jobs SET updated_at=? WHERE id=?", (now, lease.job_id)
            )
            record_event(
                connection,
                lease.job_id,
                "checkpointed",
                now,
                {"step_id": step_id, "generation": lease.generation},
            )
            return job_from_row(require_job(connection, lease.job_id))

    def complete(self, lease: Lease, result: dict, now: float) -> Job:
        encoded = json_object(result, "job result")
        with self.database.transaction() as connection:
            row = fenced_row(connection, lease, now)
            plan = PipelinePlan.from_dict(parse_json(row["plan_json"]))
            done = {
                item["step_id"]
                for item in connection.execute(
                    "SELECT step_id FROM pipeline_checkpoints WHERE job_id=?",
                    (lease.job_id,),
                )
            }
            if done != {step.id for step in plan.steps}:
                raise ConflictError(
                    "all planned steps must be checkpointed before completion"
                )
            connection.execute(
                """UPDATE pipeline_jobs SET state='succeeded',result_json=?,updated_at=?,
                worker=NULL,lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?""",
                (encoded, now, lease.job_id),
            )
            record_event(
                connection,
                lease.job_id,
                "succeeded",
                now,
                {"generation": lease.generation},
            )
            return job_from_row(require_job(connection, lease.job_id))

    def fail(self, lease: Lease, error: str, now: float, retryable: bool) -> Job:
        if not isinstance(error, str) or not error or len(error) > 2000:
            raise ValidationError("failure description must contain 1..2000 characters")
        if type(retryable) is not bool:
            raise ValidationError("retryable must be boolean")
        with self.database.transaction() as connection:
            row = fenced_row(connection, lease, now)
            transition_failed(connection, row, error, now, retryable)
            return job_from_row(require_job(connection, lease.job_id))
