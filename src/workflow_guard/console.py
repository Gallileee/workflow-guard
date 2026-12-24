"""Text a workflow wrote, made safe to print: a character the output can't hold must not stop the
run, and a value must not be able to start a line of its own."""

from __future__ import annotations

import re
from typing import TextIO

_PAIR = re.compile("[\ud800-\udbff][\udc00-\udfff]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def clean(text: str) -> str:
    """``text`` without lone surrogates. YAML's ``"\\ud800"`` is half a character, which no
    encoding has: it is shown as it was written. Two halves in a row become their character."""
    text = _PAIR.sub(lambda m: m[0].encode("utf-16-le", "surrogatepass").decode("utf-16-le"), text)
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def one_line(text: str) -> str:
    """``text`` with control characters escaped. A line break in a value could otherwise fake a
    finding or, in a GitHub Actions log, run a command such as ``::add-mask::``; an escape
    character could hide text in a terminal."""
    return _CONTROL.sub(lambda m: f"\\x{ord(m[0]):02x}" if ord(m[0]) < 256 else f"\\u{ord(m[0]):04x}", text)


class Console:
    """A stream for ``print`` that escapes (``\\u2192``) what the real one can't encode, such as
    the Windows consoles with cp1250 or cp1252, instead of failing half way."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def write(self, text: str) -> int:
        encoding = getattr(self._stream, "encoding", None) or "utf-8"
        return self._stream.write(clean(text).encode(encoding, "backslashreplace").decode(encoding))

    def flush(self) -> None:
        self._stream.flush()
