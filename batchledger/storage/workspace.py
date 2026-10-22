"""Workspace layout and strict initialization; no implicit home-directory writes."""

from pathlib import Path

from batchledger.errors import ConflictError, NotFoundError
from batchledger.storage.atomic import write_text
from batchledger.storage.config import WorkspaceConfig
from batchledger.storage.database import Database


class Workspace:
    """An explicit directory containing configuration and a local catalog."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().absolute()
        self.config_path = self.root / "workspace.json"
        self.database_path = self.root / "catalog.sqlite3"
        if not self.config_path.is_file():
            raise NotFoundError("workspace is not initialized; run init first")
        if self.root.is_symlink() or self.config_path.is_symlink():
            raise ConflictError(
                "workspace root and configuration must not be symbolic links"
            )
        self.config = WorkspaceConfig.load(self.config_path)

    @classmethod
    def initialize(
        cls, root: Path, config: WorkspaceConfig | None = None
    ) -> "Workspace":
        root = Path(root).expanduser().absolute()
        if root.is_symlink():
            raise ConflictError("workspace root must not be a symbolic link")
        root.mkdir(parents=True, exist_ok=True)
        config_path = root / "workspace.json"
        selected = config or WorkspaceConfig()
        if config_path.exists():
            existing = cls(root)
            if config is not None and existing.config != selected:
                raise ConflictError("existing workspace configuration differs")
            with existing.database() as database:
                database.check()
            return existing
        if (root / "catalog.sqlite3").exists():
            raise ConflictError(
                "unmanaged catalog exists without workspace configuration"
            )
        write_text(config_path, selected.to_json())
        with Database(root / "catalog.sqlite3", selected):
            pass
        return cls(root)

    def database(self) -> Database:
        """Open a separate connection; callers own its context lifecycle."""
        if not self.database_path.is_file():
            raise NotFoundError("workspace catalog is missing; restore a backup")
        return Database(self.database_path, self.config)
