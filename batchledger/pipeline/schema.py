"""Version the queue separately from the catalog without implicit DDL commits."""

from batchledger.errors import IntegrityError
from batchledger.storage.database import Database


# Additive indexes do not change the version-one table/row contract. Older
# readers can keep using these workspaces and backups without a format migration.
LISTING_INDEXES = (
    "CREATE INDEX IF NOT EXISTS pipeline_created ON pipeline_jobs(created_at, id)",
    "CREATE INDEX IF NOT EXISTS pipeline_state_created ON pipeline_jobs(state, created_at, id)",
)


STATEMENTS = (
    """CREATE TABLE pipeline_jobs (
        id TEXT PRIMARY KEY,
        idempotency_key TEXT NOT NULL UNIQUE,
        request_hash TEXT NOT NULL,
        plan_json TEXT NOT NULL,
        policy_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','running','succeeded','dead','cancelled')),
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
        max_attempts INTEGER NOT NULL CHECK(max_attempts > 0),
        generation INTEGER NOT NULL DEFAULT 0 CHECK(generation >= 0),
        available_at REAL NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        worker TEXT,
        lease_token TEXT,
        lease_until REAL,
        result_json TEXT,
        last_error TEXT,
        CHECK ((state = 'running') = (lease_token IS NOT NULL)),
        CHECK ((state = 'running') = (lease_until IS NOT NULL))
    )""",
    """CREATE INDEX pipeline_ready ON pipeline_jobs(state, available_at, created_at, id)""",
    """CREATE TABLE pipeline_checkpoints (
        job_id TEXT NOT NULL REFERENCES pipeline_jobs(id),
        step_id TEXT NOT NULL,
        result_json TEXT NOT NULL,
        generation INTEGER NOT NULL,
        completed_at REAL NOT NULL,
        PRIMARY KEY(job_id, step_id)
    )""",
    """CREATE TABLE pipeline_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL REFERENCES pipeline_jobs(id),
        kind TEXT NOT NULL,
        at REAL NOT NULL,
        details_json TEXT NOT NULL
    )""",
    """CREATE INDEX pipeline_event_lookup ON pipeline_events(job_id, id)""",
)


def install(database: Database) -> None:
    """Install queue version one atomically or reject an unknown future schema."""
    with database.transaction() as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS pipeline_schema (name TEXT PRIMARY KEY, version INTEGER NOT NULL)"
        )
        row = connection.execute(
            "SELECT version FROM pipeline_schema WHERE name='jobs'"
        ).fetchone()
        if row is not None:
            if row["version"] != 1:
                raise IntegrityError("unsupported pipeline schema version")
        else:
            for statement in STATEMENTS:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO pipeline_schema(name, version) VALUES ('jobs', 1)"
            )
        for statement in LISTING_INDEXES:
            connection.execute(statement)
