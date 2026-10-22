"""ZIP directory admission before opening any member; no extraction is performed."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import stat
import struct
import unicodedata
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.options import ReadOptions


@dataclass(frozen=True)
class ArchiveMember:
    """An admitted data member; ordering is by its exact portable path."""

    name: str
    format: str
    size_bytes: int
    compressed_bytes: int


def check_directory_budget(path: Path, options: ReadOptions) -> None:
    """Bound central-directory allocation before ZipFile reads all metadata.

    Multi-volume and ZIP64 archives are unsupported. Their scale is incompatible
    with this adapter's intentionally bounded local batch contract.
    """
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(max(0, size - 65_557))
        tail = stream.read(65_557)
    marker = tail.rfind(b"PK\x05\x06")
    if marker < 0 or len(tail) - marker < 22:
        raise IntakeError("ZIP end-of-directory record is missing", source=path.name)
    values = struct.unpack("<4s4H2LH", tail[marker : marker + 22])
    _, disk, directory_disk, disk_count, total_count, metadata_size, offset, comment = (
        values
    )
    if marker + 22 + comment != len(tail):
        raise IntakeError(
            "ZIP end-of-directory length is inconsistent", source=path.name
        )
    if disk or directory_disk or disk_count != total_count:
        raise IntakeError("multi-volume ZIP archives are unsupported", source=path.name)
    if total_count == 65535 or metadata_size == 0xFFFFFFFF or offset == 0xFFFFFFFF:
        raise IntakeError("ZIP64 archives are unsupported", source=path.name)
    if total_count > options.max_archive_members:
        raise IntakeLimitError("ZIP exceeds member count limit", source=path.name)
    if metadata_size > options.max_archive_metadata_bytes:
        raise IntakeLimitError("ZIP exceeds metadata byte limit", source=path.name)
    if offset + metadata_size > size - comment - 22:
        raise IntakeError("ZIP directory lies outside archive bounds", source=path.name)


def _portable_name(info: ZipInfo, source: str) -> str:
    name = info.orig_filename
    if not name or any(
        ord(character) < 32 or ord(character) == 127 for character in name
    ):
        raise IntakeError(
            "ZIP member has an empty or control-character name", source=source
        )
    if "\\" in name or ":" in name or name.startswith("/"):
        raise IntakeError(
            "ZIP member path is not a portable relative path", source=source
        )
    parts = name.rstrip("/").split("/")
    if any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in parts):
        raise IntakeError("ZIP member path contains unsafe components", source=source)
    if info.filename != info.orig_filename:
        raise IntakeError("ZIP member name was truncated", source=source)
    return unicodedata.normalize("NFC", name.rstrip("/")).casefold()


def admit_members(
    archive: ZipFile, options: ReadOptions, source: str
) -> list[ArchiveMember]:
    """Validate every directory entry, then choose supported data files.

    Unsupported file extensions are ignored only after the same security and
    size checks as data members. Selection never exempts other members from review.
    """
    entries = archive.infolist()
    if len(entries) > options.max_archive_members:
        raise IntakeLimitError("ZIP exceeds member count limit", source=source)
    seen: set[str] = set()
    total = 0
    members: list[ArchiveMember] = []
    formats = {".csv": "csv", ".jsonl": "jsonl", ".ndjson": "jsonl", ".json": "json"}
    for info in entries:
        normalized = _portable_name(info, source)
        if normalized in seen:
            raise IntakeError(
                "ZIP contains duplicate or colliding member names", source=source
            )
        seen.add(normalized)
        mode = stat.S_IFMT(info.external_attr >> 16)
        if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise IntakeError(
                "ZIP links and special-file members are forbidden", source=source
            )
        if (mode == stat.S_IFDIR and not info.is_dir()) or (
            mode == stat.S_IFREG and info.is_dir()
        ):
            raise IntakeError("ZIP directory metadata is inconsistent", source=source)
        if info.flag_bits & (1 | 64):
            raise IntakeError("encrypted ZIP members are forbidden", source=source)
        if info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise IntakeError("unsupported ZIP compression method", source=source)
        if info.file_size > options.max_file_bytes:
            raise IntakeLimitError("ZIP member exceeds byte limit", source=source)
        total += info.file_size
        if total > options.max_archive_bytes:
            raise IntakeLimitError(
                "ZIP exceeds total expanded byte limit", source=source
            )
        if info.file_size > options.max_compression_ratio * info.compress_size:
            raise IntakeLimitError(
                "ZIP member exceeds compression ratio limit", source=source
            )
        if info.is_dir():
            if info.file_size:
                raise IntakeError("ZIP directory contains data bytes", source=source)
            continue
        format_name = formats.get(PurePosixPath(info.filename).suffix.lower())
        if format_name:
            members.append(
                ArchiveMember(
                    info.filename, format_name, info.file_size, info.compress_size
                )
            )
    members.sort(key=lambda item: item.name)
    if options.archive_member is not None:
        members = [item for item in members if item.name == options.archive_member]
    if not members:
        raise IntakeError(
            "ZIP contains no selected supported data members", source=source
        )
    return members
