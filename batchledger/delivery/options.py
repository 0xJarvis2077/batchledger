"""Explicit limits and presentation choices for offline bundle operations."""

from dataclasses import asdict, dataclass

from batchledger.errors import ValidationError
from batchledger.storage.identifiers import integer


@dataclass(frozen=True)
class JsonlLimits:
    """Bounds on complete typed-record exports, including newline bytes."""

    max_bytes: int = 512 * 1024 * 1024
    max_record_bytes: int = 1024 * 1024
    max_rows: int = 1_000_000

    def __post_init__(self) -> None:
        for key, value in asdict(self).items():
            integer(value, key, 1)


@dataclass(frozen=True)
class BundleLimits:
    """Bounds apply to declared ZIP sizes and actual bytes read or produced."""

    max_archive_bytes: int = 512 * 1024 * 1024
    max_member_bytes: int = 512 * 1024 * 1024
    max_total_bytes: int = 768 * 1024 * 1024
    max_manifest_bytes: int = 1024 * 1024
    max_record_bytes: int = 1024 * 1024
    max_rows: int = 1_000_000
    max_compression_ratio: int = 1000
    max_csv_columns: int = 1024

    def __post_init__(self) -> None:
        for key, value in asdict(self).items():
            integer(value, key, 1)


@dataclass(frozen=True)
class ExportOptions:
    """CSV is a presentation view; JSONL remains the authoritative typed data."""

    include_csv: bool = False
    csv_columns: tuple[str, ...] | None = None
    formula_escape: bool = True

    def __post_init__(self) -> None:
        if type(self.include_csv) is not bool or type(self.formula_escape) is not bool:
            raise ValidationError("include_csv and formula_escape must be booleans")
        if self.csv_columns is not None:
            if not isinstance(self.csv_columns, tuple):
                raise ValidationError("csv_columns must be a tuple of field names")
            if any(not isinstance(item, str) or not item for item in self.csv_columns):
                raise ValidationError("CSV column names must be nonempty strings")
            if len(set(self.csv_columns)) != len(self.csv_columns):
                raise ValidationError("CSV columns must be unique")
            if not self.include_csv:
                raise ValidationError("csv_columns requires include_csv")

    def to_dict(self, resolved_columns: list[str] | None = None) -> dict:
        return {
            "csv": self.include_csv,
            "csv_columns": resolved_columns if self.include_csv else None,
            "formula_escape": self.formula_escape,
        }
