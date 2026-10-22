"""ZIP member allowlisting and expanded-byte resource checks."""

import hashlib
import stat
import struct
from typing import IO
import zipfile

from batchledger.errors import IntegrityError
from batchledger.delivery.manifest import OPTIONAL_MEMBERS, REQUIRED_MEMBERS
from batchledger.delivery.options import BundleLimits


def preflight_directory(source: IO[bytes]) -> None:
    """Scan at most four central entries before ZipFile allocates ZipInfo objects.

    Bundle names form a fixed allowlist. Even maximal ZIP extra/comment fields
    cannot justify more than four 46-byte headers plus three 16-bit-sized fields
    per entry. Reading those fields is unnecessary; their bounds are checked and
    skipped. ZIP64, multipart archives and prefixed archives are unsupported.
    """
    source.seek(0, 2)
    size = source.tell()
    tail_size = min(size, 65_557)
    source.seek(size - tail_size)
    tail = source.read(tail_size)
    marker = tail.rfind(b"PK\x05\x06")
    if marker < 0 or len(tail) - marker < 22:
        raise IntegrityError("ZIP end-of-directory record is missing")
    fields = struct.unpack("<4s4H2LH", tail[marker : marker + 22])
    _, disk, directory_disk, disk_count, count, directory_size, offset, comment = fields
    if marker + 22 + comment != len(tail):
        raise IntegrityError("ZIP end-of-directory length is inconsistent")
    if disk or directory_disk or disk_count != count:
        raise IntegrityError("Multipart ZIP bundles are unsupported")
    if count == 65_535 or directory_size == 0xFFFFFFFF or offset == 0xFFFFFFFF:
        raise IntegrityError("ZIP64 bundles are unsupported")
    allowed = {name.encode("ascii") for name in REQUIRED_MEMBERS | OPTIONAL_MEMBERS}
    if not len(REQUIRED_MEMBERS) <= count <= len(allowed):
        raise IntegrityError("Bundle ZIP member count exceeds its fixed schema")
    if not count * 46 <= directory_size <= len(allowed) * (46 + 3 * 65_535):
        raise IntegrityError("ZIP central directory exceeds metadata budget")
    end = size - tail_size + marker
    if offset + directory_size != end:
        raise IntegrityError("ZIP central directory bounds are inconsistent")
    source.seek(offset)
    names: set[bytes] = set()
    while source.tell() < end:
        if len(names) >= len(allowed):
            raise IntegrityError("Bundle ZIP has more central entries than allowed")
        header = source.read(46)
        if len(header) != 46 or header[:4] != b"PK\x01\x02":
            raise IntegrityError("ZIP central entry is malformed")
        entry = struct.unpack("<4s6H3I5H2I", header)
        name_length, extra_length, comment_length, entry_disk = entry[10:14]
        if entry_disk:
            raise IntegrityError("Multipart ZIP member is unsupported")
        if name_length > max(map(len, allowed)):
            raise IntegrityError("Bundle contains a non-allowlisted member name")
        member = source.read(name_length)
        if member not in allowed:
            raise IntegrityError("Bundle contains a non-allowlisted member name")
        if member in names:
            raise IntegrityError("Bundle contains duplicate member names")
        names.add(member)
        following = source.tell() + extra_length + comment_length
        if following > end:
            raise IntegrityError("ZIP central entry exceeds directory bounds")
        source.seek(following)
    if len(names) != count or source.tell() != end:
        raise IntegrityError("ZIP member count disagrees with central directory")
    if not {name.encode("ascii") for name in REQUIRED_MEMBERS} <= names:
        raise IntegrityError("Bundle is missing required members")
    source.seek(0)


def inspect_members(
    archive: zipfile.ZipFile, limits: BundleLimits
) -> dict[str, zipfile.ZipInfo]:
    """Reject dangerous metadata before opening any compressed member."""
    members: dict[str, zipfile.ZipInfo] = {}
    total = 0
    allowed = REQUIRED_MEMBERS | OPTIONAL_MEMBERS
    for info in archive.infolist():
        if info.filename not in allowed or info.orig_filename != info.filename:
            raise IntegrityError(
                "Bundle contains a non-allowlisted or unsafe member name"
            )
        if info.filename in members:
            raise IntegrityError("Bundle contains duplicate member names")
        mode = info.external_attr >> 16
        if info.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG):
            raise IntegrityError(
                "Bundle members must be regular files, not links or devices"
            )
        if info.flag_bits & 1:
            raise IntegrityError("Encrypted bundle members are unsupported")
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise IntegrityError("Unsupported ZIP compression method")
        if info.file_size > limits.max_member_bytes:
            raise IntegrityError("Bundle member exceeds expanded byte limit")
        if info.file_size > max(info.compress_size, 1) * limits.max_compression_ratio:
            raise IntegrityError("Bundle member exceeds compression ratio limit")
        total += info.file_size
        if total > limits.max_total_bytes:
            raise IntegrityError("Bundle exceeds total expanded byte limit")
        members[info.filename] = info
    if not REQUIRED_MEMBERS.issubset(members):
        raise IntegrityError("Bundle is missing required members")
    return members


def member_summary(archive: zipfile.ZipFile, member: str, maximum: int) -> dict:
    """Hash streamed expanded bytes and compare their actual declared size."""
    hasher = hashlib.sha256()
    size = 0
    with archive.open(member) as source:
        for block in iter(lambda: source.read(65536), b""):
            size += len(block)
            if size > maximum:
                raise IntegrityError("Actual expanded member exceeds byte limit")
            hasher.update(block)
    if size != archive.getinfo(member).file_size:
        raise IntegrityError("Expanded member size disagrees with ZIP directory")
    return {"sha256": hasher.hexdigest(), "bytes": size}


def small_member(archive: zipfile.ZipFile, member: str, maximum: int) -> bytes:
    """Read bounded metadata, rejecting an oversized declaration before allocation."""
    if archive.getinfo(member).file_size > maximum:
        raise IntegrityError(f"{member} exceeds metadata byte limit")
    with archive.open(member) as source:
        data = source.read(maximum + 1)
        if len(data) > maximum or source.read(1):
            raise IntegrityError(f"{member} exceeds actual metadata byte limit")
    return data
