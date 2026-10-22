"""ZIP member allowlisting and expanded-byte resource checks."""

import hashlib
import stat
import zipfile

from batchledger.errors import IntegrityError
from batchledger.delivery.manifest import OPTIONAL_MEMBERS, REQUIRED_MEMBERS
from batchledger.delivery.options import BundleLimits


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
