"""Stable error categories shared by adapters and domain services."""


class BatchLedgerError(Exception):
    """Expected domain error safe to show at a command boundary."""

    code = "batchledger_error"


class ValidationError(BatchLedgerError):
    """Input or configuration does not satisfy its declared contract."""

    code = "validation_error"


class ConflictError(BatchLedgerError):
    """Operation conflicts with an existing immutable identity or state."""

    code = "conflict"


class NotFoundError(BatchLedgerError):
    """Requested catalog resource does not exist."""

    code = "not_found"


class IntegrityError(BatchLedgerError):
    """Stored or delivered bytes do not match their integrity claims."""

    code = "integrity_error"


class LeaseError(BatchLedgerError):
    """Worker no longer owns a valid lease."""

    code = "lease_error"
