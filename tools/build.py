"""Build a deterministic, dependency-free executable zipapp."""

from pathlib import Path
import zipfile


def build(root: Path, destination: Path) -> Path:
    """Package Python source only, with fixed ZIP metadata and stable ordering."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    entry = "from batchledger.cli import main\nraise SystemExit(main())\n"
    entries = {"__main__.py": entry.encode("utf-8")}
    for path in sorted((root / "batchledger").rglob("*.py")):
        entries[path.relative_to(root).as_posix()] = path.read_bytes()
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(entries.items()):
            info = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return destination


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    print(build(root, root / "dist" / "batchledger.pyz"))
