"""Shared error type and strict bounds helpers for the source readers."""

import math
import struct


class SourceFormatError(ValueError):
    """A Source file is truncated, has a bad version or contains an invalid offset or count."""


def need(data, ofs, size, path, what):
    """Raises SourceFormatError when [ofs, ofs + size) is outside the file."""
    if size < 0 or ofs < 0 or ofs + size > len(data):
        raise SourceFormatError(f"{path}: {what} is out of range (offset {ofs}, size {size}, file {len(data)} bytes)")


def i32(data, ofs, path, what):
    need(data, ofs, 4, path, what)
    return struct.unpack_from("<i", data, ofs)[0]


def f32s(data, ofs, count, path, what):
    need(data, ofs, 4 * count, path, what)
    values = struct.unpack_from(f"<{count}f", data, ofs)
    if not all(math.isfinite(v) for v in values):
        raise SourceFormatError(f"{path}: {what} contains a non-finite value")
    return values


def cstr(data, ofs, path, what, limit=None):
    """Reads a NUL-terminated latin-1 string that must end before the file end."""
    if ofs < 0 or ofs >= len(data):
        raise SourceFormatError(f"{path}: {what} string offset {ofs} is out of range")
    end_limit = len(data) if limit is None else min(len(data), ofs + limit)
    end = data.find(b"\0", ofs, end_limit)
    if end < 0:
        if limit is None:
            raise SourceFormatError(f"{path}: {what} string is not terminated")
        end = end_limit
    return bytes(data[ofs:end]).decode("latin-1")


def rel_cstr(data, base, rel, path, what):
    if rel < 0:
        raise SourceFormatError(f"{path}: {what} string offset {rel} is negative")
    return cstr(data, base + rel, path, what)
