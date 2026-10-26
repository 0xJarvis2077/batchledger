"""Read-only checks of the version-one queue's persisted execution evidence."""

import re
import sqlite3

from batchledger.codec import canonical_json, digest, parse_json
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.pipeline.plan import PipelinePlan
from batchledger.pipeline.retry import RetryPolicy
from batchledger.pipeline.schema import STATEMENTS
from batchledger.pipeline.validation import (
    closed_shape,
    identifier,
    json_object,
    timestamp,
)
from batchledger.storage.database import Database
from batchledger.storage.identifiers import integer


TABLES = ("pipeline_schema", "pipeline_jobs", "pipeline_checkpoints", "pipeline_events")


def _schema(connection: sqlite3.Connection) -> bool:
    objects = {
        row[0]: row[1]
        for row in connection.execute(
            "SELECT name, type FROM sqlite_master WHERE name IN (?,?,?,?)", TABLES
        )
    }
    if not set(objects).intersection(TABLES):
        return False
    if any(objects.get(table) != "table" for table in TABLES):
        raise IntegrityError("queue schema is incomplete")
    expected = sqlite3.connect(":memory:")
    try:
        expected.execute(
            "CREATE TABLE pipeline_schema (name TEXT PRIMARY KEY, version INTEGER NOT NULL)"
        )
        for statement in STATEMENTS:
            expected.execute(statement)
        for table in TABLES:
            for pragma in ("table_info", "foreign_key_list"):
                query = f"PRAGMA {pragma}({table})"
                if [tuple(row) for row in connection.execute(query)] != [
                    tuple(row) for row in expected.execute(query)
                ]:
                    raise IntegrityError("queue table structure is unsupported")
            if connection.execute(f"PRAGMA foreign_key_check({table})").fetchone():
                raise IntegrityError("queue references missing jobs")
    finally:
        expected.close()
    version = connection.execute(
        "SELECT version FROM pipeline_schema WHERE name='jobs'"
    ).fetchone()
    if version is None or type(version[0]) is not int or version[0] != 1:
        raise IntegrityError("unsupported queue schema version")
    if connection.execute(
        """SELECT 1 FROM pipeline_jobs GROUP BY idempotency_key
           HAVING COUNT(*) > 1 LIMIT 1"""
    ).fetchone():
        raise IntegrityError("queue request keys are not unique")
    return True


def _object(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    where: str,
    parameters: tuple,
    label: str,
    max_bytes: int,
    budget: str | None = None,
) -> dict:
    # Table, column and predicate are internal constants; only values are bound.
    kind, size = connection.execute(
        f"SELECT typeof({column}), length(CAST({column} AS BLOB)) FROM {table} WHERE {where}",
        parameters,
    ).fetchone()
    if kind != "text":
        raise IntegrityError(f"queue {label} must be stored JSON text")
    if size > max_bytes:
        detail = (
            f"raise {budget} if this verification budget is too small"
            if budget
            else "exceeds its persisted byte limit"
        )
        raise IntegrityError(f"queue {label}: {detail}")
    encoded = connection.execute(
        f"SELECT {column} FROM {table} WHERE {where}", parameters
    ).fetchone()[0]
    value = parse_json(encoded)
    if not isinstance(value, dict):
        raise IntegrityError(f"queue {label} must be a JSON object")
    if canonical_json(value) != encoded:
        raise IntegrityError(f"queue {label} is not canonical JSON")
    return value


def _job(
    connection: sqlite3.Connection, row: sqlite3.Row, max_policy_bytes: int
) -> PipelinePlan:
    if not isinstance(row["id"], str) or not re.fullmatch(r"[0-9a-f]{32}", row["id"]):
        raise IntegrityError("queue job ID is invalid")
    key = row["idempotency_key"]
    if (
        not isinstance(key, str)
        or not 1 <= len(key) <= 128
        or any(ord(character) < 32 for character in key)
    ):
        raise IntegrityError("queue request key is invalid")
    plan = PipelinePlan.from_dict(
        _object(
            connection,
            "pipeline_jobs",
            "plan_json",
            "id=?",
            (row["id"],),
            "plan",
            1_048_576,
        )
    )
    policy_value = _object(
        connection,
        "pipeline_jobs",
        "policy_json",
        "id=?",
        (row["id"],),
        "retry policy",
        max_policy_bytes,
        "max_policy_bytes",
    )
    policy_fields = {"max_attempts", "base_delay", "max_delay"}
    closed_shape(policy_value, policy_fields, policy_fields, "retry policy")
    policy = RetryPolicy(**policy_value)
    if row["request_hash"] != digest(
        {"plan": plan.to_dict(), "retry": policy.to_dict()}
    ):
        raise IntegrityError("queue request hash does not match its plan and policy")
    integer(row["attempts"], "attempts", 0, policy.max_attempts)
    integer(row["generation"], "generation")
    if row["max_attempts"] != policy.max_attempts:
        raise IntegrityError("queue attempt budget disagrees with its retry policy")
    for field in ("available_at", "created_at", "updated_at"):
        timestamp(row[field])
    state = row["state"]
    if state not in ("pending", "running", "succeeded", "dead", "cancelled"):
        raise IntegrityError("queue job state is invalid")
    if state == "running":
        identifier(row["worker"], "worker")
        if not isinstance(row["lease_token"], str) or not re.fullmatch(
            r"[0-9a-f]{32}", row["lease_token"]
        ):
            raise IntegrityError("queue lease token is invalid")
        timestamp(row["lease_until"])
        if row["attempts"] == 0 or row["generation"] == 0:
            raise IntegrityError("running queue job has no claimed attempt")
    elif any(
        row[field] is not None for field in ("worker", "lease_token", "lease_until")
    ):
        raise IntegrityError("inactive queue job retains lease credentials")
    if state == "succeeded":
        json_object(
            _object(
                connection,
                "pipeline_jobs",
                "result_json",
                "id=?",
                (row["id"],),
                "job result",
                262_144,
            ),
            "job result",
        )
    elif row["has_result"]:
        raise IntegrityError("unfinished queue job has a final result")
    if row["last_error"] is not None and (
        not isinstance(row["last_error"], str)
        or not 1 <= len(row["last_error"]) <= 2000
    ):
        raise IntegrityError("queue failure description is invalid")
    return plan


def _checkpoints(
    connection: sqlite3.Connection, row: sqlite3.Row, plan: PipelinePlan
) -> int:
    done = set()
    for checkpoint in connection.execute(
        "SELECT step_id, generation, completed_at FROM pipeline_checkpoints WHERE job_id=?",
        (row["id"],),
    ):
        plan.step(checkpoint["step_id"])
        integer(checkpoint["generation"], "checkpoint generation", 1, row["generation"])
        timestamp(checkpoint["completed_at"])
        json_object(
            _object(
                connection,
                "pipeline_checkpoints",
                "result_json",
                "job_id=? AND step_id=?",
                (row["id"], checkpoint["step_id"]),
                "checkpoint result",
                262_144,
            ),
            "checkpoint result",
        )
        done.add(checkpoint["step_id"])
    for step_id in done:
        if not set(plan.step(step_id).depends_on) <= done:
            raise IntegrityError("queue checkpoint dependencies are missing")
    if row["state"] == "succeeded" and done != {step.id for step in plan.steps}:
        raise IntegrityError("successful queue job is missing checkpoints")
    return len(done)


def verify_queue(
    database: Database,
    *,
    max_policy_bytes: int = 1_048_576,
    max_event_bytes: int = 1_048_576,
) -> dict:
    """Check durable queue evidence without installing, claiming or recovering it.

    Auxiliary policy/event budgets bound this verification, not queue admission;
    callers can explicitly raise them for larger historical evidence. Plans and
    results retain their existing admission limits. No handler is invoked and no
    external dataset, source path or side effect is checked.
    """
    integer(max_policy_bytes, "max_policy_bytes", 1)
    integer(max_event_bytes, "max_event_bytes", 1)
    try:
        with database.transaction(write=False) as connection:
            if not _schema(connection):
                return {
                    "verified": True,
                    "installed": False,
                    "schema_version": None,
                    "jobs": 0,
                    "checkpoints": 0,
                    "events": 0,
                }
            jobs, checkpoints, events = 0, 0, 0
            for row in connection.execute(
                """SELECT id, idempotency_key, request_hash, state, attempts,
                          max_attempts, generation, available_at, created_at, updated_at,
                          worker, lease_token, lease_until, last_error,
                          result_json IS NOT NULL AS has_result
                   FROM pipeline_jobs ORDER BY id"""
            ):
                plan = _job(connection, row, max_policy_bytes)
                checkpoints += _checkpoints(connection, row, plan)
                jobs += 1
            for event in connection.execute(
                "SELECT id, kind, at FROM pipeline_events ORDER BY id"
            ):
                integer(event["id"], "event ID", 1)
                if not isinstance(event["kind"], str):
                    raise IntegrityError("queue event kind is not text")
                timestamp(event["at"])
                _object(
                    connection,
                    "pipeline_events",
                    "details_json",
                    "id=?",
                    (event["id"],),
                    "event details",
                    max_event_bytes,
                    "max_event_bytes",
                )
                events += 1
            return {
                "verified": True,
                "installed": True,
                "schema_version": 1,
                "jobs": jobs,
                "checkpoints": checkpoints,
                "events": events,
            }
    except ValidationError as exc:
        raise IntegrityError(
            "queue contains invalid persisted execution evidence"
        ) from exc
    except sqlite3.DatabaseError as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 255
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ConflictError("pipeline queue is busy; retry later") from exc
        raise IntegrityError("queue evidence cannot be read consistently") from exc
    except UnicodeError as exc:
        raise IntegrityError("queue evidence cannot be read consistently") from exc
