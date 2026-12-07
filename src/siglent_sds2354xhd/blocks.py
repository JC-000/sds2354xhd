"""IEEE 488.2 definite-length block parsing and the raw PNG reply.

Observed on this firmware (docs/protocol-notes.md):

- `:WAV:PRE?`  -> `#9` + nine digits + 346 bytes + LF.
- `:WAV:DATA?` -> `#5` + five digits + data + LF LF (two line feeds).
- `:PRIN? PNG` -> a raw PNG with no block header + one LF.

The declared length is always used; terminators are never stripped blindly.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import BlockError

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_IEND = b"IEND"
# How far into a reply to look for the '#': a stale LF may precede it.
_MAX_LEAD = 20


@dataclass
class Block:
    payload: bytes
    leading: bytes  # bytes before the '#'
    trailing: bytes  # bytes after the declared payload (terminators)


def parse_header(buf: bytes) -> tuple[int, int]:
    """Return (payload_offset, payload_length) of a definite-length block."""
    idx = buf.find(b"#", 0, _MAX_LEAD)
    if idx < 0:
        raise BlockError(f"no '#' block header in the first {_MAX_LEAD} bytes: {buf[:24]!r}")
    if idx + 2 > len(buf):
        raise BlockError("truncated block header")
    ndig_ch = buf[idx + 1:idx + 2]
    if not ndig_ch.isdigit():
        raise BlockError(f"bad block header: {buf[idx:idx + 12]!r}")
    ndig = int(ndig_ch)
    if ndig == 0:
        raise BlockError("indefinite-length blocks (#0) are not supported")
    start = idx + 2 + ndig
    digits = buf[idx + 2:start]
    if len(digits) < ndig or not digits.isdigit():
        raise BlockError(f"bad block length field: {buf[idx:idx + 14]!r}")
    return start, int(digits)


def parse_block(buf: bytes) -> Block:
    """Split a reply into its payload and what surrounds it, using the declared
    length. Raises BlockError if the reply holds fewer bytes than declared."""
    start, length = parse_header(buf)
    end = start + length
    if len(buf) < end:
        raise BlockError(f"block truncated: header declares {length} bytes, "
                         f"{len(buf) - start} arrived")
    idx = buf.find(b"#", 0, _MAX_LEAD)
    return Block(bytes(buf[start:end]), bytes(buf[:idx]), bytes(buf[end:]))


def extract_png(buf: bytes) -> bytes:
    """The PNG inside a `:PRIN? PNG` reply: raw image plus one trailing LF.
    Cuts after the IEND chunk (type + 4 CRC bytes) when it is present, so the
    result is exact whatever the terminator was."""
    start = buf.find(PNG_MAGIC)
    if start < 0:
        raise BlockError(f"reply is not a PNG: {buf[:16]!r}")
    end = buf.rfind(_IEND)
    if end >= 0 and end + 8 <= len(buf):
        return bytes(buf[start:end + 8])
    return bytes(buf[start:].rstrip(b"\n"))
