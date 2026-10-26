"""Explicit bounded retry delays without sleeping or hidden clock reads."""

from dataclasses import dataclass

from batchledger.errors import ValidationError
from batchledger.pipeline.validation import positive_integer, timestamp


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 300.0

    def __post_init__(self) -> None:
        positive_integer(self.max_attempts, "max_attempts", 100)
        timestamp(self.base_delay)
        timestamp(self.max_delay)
        if self.base_delay > self.max_delay:
            raise ValidationError("base_delay cannot exceed max_delay")

    def delay(self, failed_attempt: int) -> float:
        positive_integer(failed_attempt, "failed_attempt", 100)
        return min(self.max_delay, self.base_delay * (2 ** (failed_attempt - 1)))

    def next_available_at(
        self, failed_attempt: int, *, now: float, retryable: bool = True
    ) -> float | None:
        """Return the retry deadline, or None when the failure is terminal."""
        positive_integer(failed_attempt, "failed_attempt", 100)
        observed = timestamp(now)
        if type(retryable) is not bool:
            raise ValidationError("retryable must be boolean")
        if not retryable or failed_attempt >= self.max_attempts:
            return None
        return timestamp(observed + self.delay(failed_attempt))

    def to_dict(self) -> dict:
        return {
            "max_attempts": self.max_attempts,
            "base_delay": self.base_delay,
            "max_delay": self.max_delay,
        }
