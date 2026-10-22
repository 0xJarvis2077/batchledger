"""Reproducible ZIP assembly and atomic, no-overwrite publication."""

import os
from pathlib import Path
import zipfile

from batchledger.errors import ConflictError, ValidationError


def write_archive(files: dict[str, Path], destination: Path, maximum: int) -> None:
    """Stream members using fixed metadata and ZIP_STORED for stable bytes."""
    with destination.open("xb") as target:
        with zipfile.ZipFile(
            target, "w", compression=zipfile.ZIP_STORED, allowZip64=True
        ) as archive:
            for member, source in sorted(files.items()):
                info = zipfile.ZipInfo(member, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.compress_type = zipfile.ZIP_STORED
                info.external_attr = 0o100644 << 16
                info.file_size = source.stat().st_size
                with source.open("rb") as incoming, archive.open(info, "w") as outgoing:
                    for chunk in iter(lambda: incoming.read(1024 * 1024), b""):
                        outgoing.write(chunk)
                        if target.tell() > maximum:
                            raise ValidationError(
                                "Delivery archive exceeds its byte limit"
                            )
        if target.tell() > maximum:
            raise ValidationError("Delivery archive exceeds its byte limit")
        target.flush()
        os.fsync(target.fileno())


def publish_archive(staging: Path, destination: Path) -> None:
    """Use hard-link creation so a concurrent writer cannot be overwritten."""
    try:
        os.link(staging, destination)
    except FileExistsError as exc:
        raise ConflictError("Delivery destination already exists") from exc
