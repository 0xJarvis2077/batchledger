"""Exercise backup restoration and catalog integrity in a disposable workspace."""

from pathlib import Path
import tempfile

from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage.backup import check_snapshot, restore_workspace
from batchledger.storage.catalog import Catalog
from batchledger.storage.health import verify_catalog
from batchledger.storage.identifiers import content_id


def verify_backup(snapshot: Path, *, expected_sha256: str | None = None) -> dict:
    """Verify a standalone backup without publishing or retaining a restored workspace.

    The admitted byte identity is required again during restoration. All catalog
    checks run on the private restored copy, never on the caller's backup file.
    """
    if expected_sha256 is not None:
        try:
            content_id(expected_sha256)
        except ValidationError as exc:
            raise ValidationError(
                "expected_sha256 must be 64 lowercase hexadecimal characters"
            ) from exc
    admitted = check_snapshot(snapshot)
    if expected_sha256 is not None and admitted["sha256"] != expected_sha256:
        raise IntegrityError("snapshot checksum does not match expected value")
    with tempfile.TemporaryDirectory(prefix="batchledger-backup-check-") as folder:
        workspace = restore_workspace(
            snapshot, Path(folder) / "restored", expected_sha256=admitted["sha256"]
        )
        try:
            with Catalog(workspace.root) as catalog:
                checked = verify_catalog(catalog)
        except ValidationError as exc:
            raise IntegrityError("backup contains invalid catalog evidence") from exc
    return {**admitted, **checked}
