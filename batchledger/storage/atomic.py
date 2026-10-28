"""Durable atomic file publication within a caller-selected directory."""

from contextlib import contextmanager
import ctypes
import errno
import os
from pathlib import Path
import sys
import tempfile
from typing import Iterator, BinaryIO

from batchledger.errors import ConflictError


def publish_directory(source: Path, destination: Path) -> None:
    """Atomically publish a directory only if the destination does not exist.

    Plain POSIX rename replaces an empty destination directory, so a prior
    existence check cannot provide this guarantee. Fail closed when the platform
    or filesystem cannot perform an exclusive directory rename.
    """
    source, destination = Path(source), Path(destination)
    try:
        if os.name == "nt":
            # Windows os.rename fails when the destination already exists.
            os.rename(source, destination)
            return
        library = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin":
            rename = getattr(library, "renamex_np", None)
            arguments = (os.fsencode(source), os.fsencode(destination), 0x00000004)
            types = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        elif sys.platform.startswith("linux"):
            rename = getattr(library, "renameat2", None)
            arguments = (-100, os.fsencode(source), -100, os.fsencode(destination), 1)
            types = (
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            )
        else:
            rename = None
        if rename is None:
            raise OSError(errno.ENOTSUP, "exclusive directory rename is unavailable")
        rename.argtypes = types
        rename.restype = ctypes.c_int
        if rename(*arguments) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(destination))
    except OSError as exc:
        if exc.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise ConflictError("restore destination was created concurrently") from exc
        raise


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
