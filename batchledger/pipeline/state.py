"""Narrow SQL-to-domain mapping and transactional event recording."""

import sqlite3

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import NotFoundError
from batchledger.pipeline.models import Job
from batchledger.pipeline.plan import PipelinePlan


def require_job(connection: sqlite3.Connection, job_id: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM pipeline_jobs WHERE id=?", (job_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError("pipeline job does not exist")
    return row


def job_from_row(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        state=row["state"],
        plan=PipelinePlan.from_dict(parse_json(row["plan_json"])),
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        generation=row["generation"],
        available_at=row["available_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        result_json=row["result_json"],
        last_error=row["last_error"],
    )


def record_event(
    connection: sqlite3.Connection,
    job_id: str,
    kind: str,
    now: float,
    details: dict | None = None,
) -> None:
    connection.execute(
        "INSERT INTO pipeline_events(job_id,kind,at,details_json) VALUES (?,?,?,?)",
        (job_id, kind, now, canonical_json(details or {})),
    )
