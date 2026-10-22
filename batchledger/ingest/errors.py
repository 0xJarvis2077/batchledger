"""Actionable input errors, with locations but without record contents."""

from batchledger.errors import ValidationError


class IntakeError(ValidationError):
    """An external source violates the declared intake contract."""

    code = "intake_error"

    def __init__(self, message: str, *, source: str = "", line: int | None = None):
        self.source = source
        self.line = line
        location = source
        if line is not None:
            location += f":{line}"
        super().__init__(f"{location}: {message}" if location else message)


class IntakeLimitError(IntakeError):
    """A configured resource bound was exceeded; no truncation is performed."""

    code = "intake_limit"
