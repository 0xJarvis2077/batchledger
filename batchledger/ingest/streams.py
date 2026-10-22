"""Bounded binary and text streams with explicit ownership and no global state."""

from collections.abc import Iterator
from contextlib import contextmanager
import io
from typing import Any, IO, TextIO

from batchledger.ingest.errors import IntakeError, IntakeLimitError


class LimitedReader(io.RawIOBase):
    """Own a binary stream and reject reads beyond an inclusive byte limit."""

    def __init__(self, raw: IO[bytes], limit: int, source: str):
        super().__init__()
        self.raw = raw
        self.limit = limit
        self.source = source
        self.consumed = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        self._checkClosed()
        requested = min(len(buffer), self.limit - self.consumed + 1)
        data = self.raw.read(requested)
        self.consumed += len(data)
        if self.consumed > self.limit:
            raise IntakeLimitError("source exceeds byte limit", source=self.source)
        buffer[: len(data)] = data
        return len(data)

    def close(self) -> None:
        if not self.closed:
            try:
                self.raw.close()
            finally:
                super().close()


@contextmanager
def text_stream(
    raw: IO[bytes], *, limit: int, encoding: str, source: str
) -> Iterator[TextIO]:
    """Decode strictly and close all stream layers, including on cancellation."""
    bounded = LimitedReader(raw, limit, source)
    with io.TextIOWrapper(
        io.BufferedReader(bounded), encoding=encoding, newline=""
    ) as text:
        try:
            yield text
        except UnicodeError as exc:
            raise IntakeError(
                "source cannot be decoded with selected encoding", source=source
            ) from exc


def bounded_lines(text: TextIO, max_chars: int, source: str) -> Iterator[str]:
    """Yield physical lines without permitting an unbounded readline allocation.

    This is a character limit, separate from the binary source byte limit. CRLF
    and LF count as input characters. CSV logical rows may span several lines.
    """
    number = 0
    while True:
        line = text.readline(max_chars + 1)
        if not line:
            return
        number += 1
        if len(line) > max_chars:
            raise IntakeLimitError(
                "physical line exceeds character limit", source=source, line=number
            )
        if "\x00" in line:
            raise IntakeError(
                "NUL characters are not permitted", source=source, line=number
            )
        yield line
