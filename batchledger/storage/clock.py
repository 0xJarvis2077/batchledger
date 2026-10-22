"""UTC timestamps are presentation metadata, never part of content identity."""

from datetime import datetime, timezone


def utc_now() -> str:
    """Return an unambiguous UTC ISO timestamp with microsecond precision."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )
