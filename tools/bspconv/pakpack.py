"""Transparent zlib packing for the game's data files (.pmap, .ppak, .pnpc, .psnd, .pvmd, .pnav, ui.pak).

On the memory stick a packed file is:
  char magic[4] "RPKZ"
  uint32 raw_size          size after unpacking (what the engine keeps in RAM)
  uint32 raw_crc32         zlib CRC-32 of the unpacked bytes
  uint32 flags             0
  zlib stream (RFC 1950)   the file as it would be without packing
Files that do not get smaller stay raw; the engine reads both. psp/src/pakz.c and pak.c are the other
half of this format: keep the two in sync.
"""

import os
import struct
import zlib

MAGIC = b"RPKZ"
HEADER = 16
FLAGS = 0


def is_packed(blob):
    return len(blob) >= HEADER and blob[:4] == MAGIC


def raw_size_of(blob):
    """Unpacked size of a packed blob, or its size if it is raw."""
    if not is_packed(blob):
        return len(blob)
    return struct.unpack_from("<I", blob, 4)[0]


def pack_bytes(data, level=9):
    """An RPKZ container for data, or data unchanged when packing would not make it smaller."""
    data = bytes(data)
    if is_packed(data):
        return data
    payload = zlib.compress(data, level)
    if len(payload) + HEADER >= len(data):
        return data
    return MAGIC + struct.pack("<III", len(data), zlib.crc32(data) & 0xFFFFFFFF, FLAGS) + payload


def unpack_bytes(blob):
    """The bytes inside an RPKZ container (raw blobs come back unchanged). Checks size and CRC-32."""
    blob = bytes(blob)
    if not is_packed(blob):
        return blob
    if len(blob) < HEADER:
        raise ValueError("RPKZ: short header")
    raw_size, crc, flags = struct.unpack_from("<III", blob, 4)
    if flags != FLAGS:
        raise ValueError(f"RPKZ: unsupported flags {flags}")
    try:
        raw = zlib.decompress(blob[HEADER:])
    except zlib.error as e:
        raise ValueError(f"RPKZ: bad stream: {e}") from e
    if len(raw) != raw_size:
        raise ValueError(f"RPKZ: unpacked to {len(raw)} bytes, header says {raw_size}")
    if zlib.crc32(raw) & 0xFFFFFFFF != crc:
        raise ValueError("RPKZ: CRC-32 mismatch")
    return raw


def read_packed(path):
    """Reads a file and unpacks it if it is an RPKZ container."""
    with open(path, "rb") as f:
        return unpack_bytes(f.read())


def packed_header(path):
    """(raw_size, stored_size) from the file's header; both are the file size when it is not packed."""
    stored = os.path.getsize(path)
    with open(path, "rb") as f:
        hdr = f.read(HEADER)
    if len(hdr) == HEADER and hdr[:4] == MAGIC:
        return struct.unpack_from("<I", hdr, 4)[0], stored
    return stored, stored


def raw_size(path):
    """Unpacked size of a data file, without unpacking it."""
    return packed_header(path)[0]


def fmt_bytes(n, decimals=1):
    """A size for people: B, KB, MB or GB."""
    n = float(n)
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.{decimals}f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.{decimals}f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{int(n)} B"


def size_change(raw, stored, decimals=1):
    """'X MB (Y MB on card, Z% less)', or just the size when packing saved nothing."""
    if stored >= raw:
        return fmt_bytes(raw, decimals)
    return f"{fmt_bytes(raw, decimals)} -> {fmt_bytes(stored, decimals)} ({100.0 * (raw - stored) / raw:.0f}% less)"
