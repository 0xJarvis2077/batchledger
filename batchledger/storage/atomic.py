"""Durable atomic file publication within a caller-selected directory."""

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
from typing import Iterator, BinaryIO

from batchledger.errors import ConflictError


@contextmanager
def atomic_writer(destination: Path, replace: bool = False) -> Iterator[BinaryIO]:
    """Publish only after successful close; never follow a destination symlink.

    Link publication gives create-only callers an atomic no-overwrite guarantee.
    Temporary files live in the destination directory, on the same filesystem.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".batchledger-", dir=destination.parent
    )
    temporary_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            if destination.is_symlink():
                raise ConflictError("refusing to replace a symbolic link")
            os.replace(temporary_path, destination)
        else:
            try:
                os.link(temporary_path, destination)
            except FileExistsError as exc:
                raise ConflictError(
                    f"destination already exists: {destination.name}"
                ) from exc
    finally:
        temporary_path.unlink(missing_ok=True)


def write_text(destination: Path, text: str, replace: bool = False) -> None:
    """Publish UTF-8 text without an intermediate visible partial file."""
    with atomic_writer(destination, replace=replace) as stream:
        stream.write(text.encode("utf-8"))
