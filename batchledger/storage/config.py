"""Strict workspace settings persisted independently of process environment."""

from dataclasses import asdict, dataclass
from pathlib import Path

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import ValidationError
from batchledger.storage.identifiers import integer


@dataclass(frozen=True)
class WorkspaceConfig:
    """Resource bounds; changing them never changes existing dataset identity."""

    version: int = 1
    busy_timeout_ms: int = 5000
    max_record_bytes: int = 1048576
    max_dataset_rows: int = 1000000
    max_metadata_bytes: int = 65536

    def __post_init__(self) -> None:
        integer(self.version, "version", 1, 1)
        integer(self.busy_timeout_ms, "busy_timeout_ms", 0, 60000)
        integer(self.max_record_bytes, "max_record_bytes", 2, 64 * 1024 * 1024)
        integer(self.max_dataset_rows, "max_dataset_rows", 1, 10**9)
        integer(self.max_metadata_bytes, "max_metadata_bytes", 2, 1048576)

    @classmethod
    def from_dict(cls, value: dict) -> "WorkspaceConfig":
        if not isinstance(value, dict):
            raise ValidationError("workspace configuration must be an object")
        unknown = set(value) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValidationError(f"Unknown workspace settings: {sorted(unknown)}")
        return cls(**value)

    @classmethod
    def load(cls, path: Path) -> "WorkspaceConfig":
        if path.stat().st_size > 65536:
            raise ValidationError("workspace configuration exceeds 64 KiB")
        return cls.from_dict(parse_json(path.read_text(encoding="utf-8")))

    def to_json(self) -> str:
        return canonical_json(asdict(self)) + "\n"
