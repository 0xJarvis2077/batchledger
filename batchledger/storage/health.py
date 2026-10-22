"""Catalog diagnostics that recompute persisted integrity claims."""

from batchledger.storage.catalog import Catalog


def verify_catalog(catalog: Catalog) -> dict:
    """Verify database pages, every immutable dataset, and the local audit chain."""
    catalog.database.check()
    verified = []
    cursor = ""
    while True:
        page = catalog.datasets.list(after=cursor, limit=100)
        if not page:
            break
        for item in page:
            verified.append(catalog.datasets.verify(item.id))
        cursor = page[-1].id
    return {
        "verified": True,
        "datasets": len(verified),
        "records": sum(item["rows"] for item in verified),
        "audit": catalog.verify_audit(),
    }
