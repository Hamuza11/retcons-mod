"""Writer for .pmap, the PSP runtime map format. The C side is psp/src/pmap_format.h. Keep the two in sync.

The PSP loads the whole file into one buffer and uses the sections in place, so every section is
16-byte aligned and all offsets are absolute file offsets. Everything is little-endian, like the PSP.
"""

import struct

from .pakpack import pack_bytes
from .report import atomic_write

PMAP_MAGIC = b"PMAP"
PMAP_VERSION = 7  # 7: PVSM spatial visibility bit order (required); 6: coded visibility (PVSZ, SPVZ), box-bevels
MAX_TEX_LEVELS = 5

BATCH_ALPHATEST = 1
BATCH_TRANSLUCENT = 2
BATCH_NOCULL = 4


def _align(n, a=16):
    return (n + a - 1) & ~(a - 1)


class PmapWriter:
    """Sectioned container writer, also used for prop packs (magic "PPAK")."""

    def __init__(self, magic=PMAP_MAGIC, version=PMAP_VERSION):
        self.magic = magic
        self.version = version
        self.sections = []  # (id, bytes, count)

    def add(self, sid, data, count):
        assert len(sid) == 4
        self.sections.append((sid.encode("ascii"), bytes(data), count))

    def replace(self, sid, data):
        """Swaps a section's bytes for same-sized ones, e.g. to patch in offsets known only at the end."""
        key = sid.encode("ascii")
        for i, (s, old, count) in enumerate(self.sections):
            if s == key:
                assert len(old) == len(data)
                self.sections[i] = (s, bytes(data), count)
                return
        raise KeyError(sid)

    def validate_sections(self):
        """Checks that every section is well formed before the file is compressed and written."""
        if len(self.magic) != 4 or not isinstance(self.version, int) or self.version < 0:
            raise ValueError(f"bad container magic/version: {self.magic!r} v{self.version}")
        seen = set()
        for sid, data, count in self.sections:
            if len(sid) != 4:
                raise ValueError(f"section id must be 4 bytes: {sid!r}")
            if sid in seen:
                raise ValueError(f"duplicate section {sid.decode('latin-1')!r}")
            seen.add(sid)
            if not isinstance(data, (bytes, bytearray)):
                raise ValueError(f"section {sid!r} data is not bytes")
            if not isinstance(count, int) or count < 0:
                raise ValueError(f"section {sid.decode('latin-1')!r} has bad count {count!r}")
            if count > 0 and len(data) == 0:
                raise ValueError(f"section {sid.decode('latin-1')!r} has count {count} but no data")
        return True

    def write(self, path, compress=True):
        """Writes the container packed (RPKX/RPKZ) unless that would not make it smaller (compress=False: raw).
        Sections are validated before compression, and the file is replaced atomically. Returns the stored
        size; self.raw_size and self.stored_size hold both sizes afterwards."""
        self.validate_sections()
        header_size = 16 + 16 * len(self.sections)
        ofs = _align(header_size)
        table = []
        blobs = []
        for sid, data, count in self.sections:
            table.append((sid, ofs, len(data), count))
            blobs.append((ofs, data))
            ofs = _align(ofs + len(data))
        out = bytearray(ofs)
        struct.pack_into("<4sIII", out, 0, self.magic, self.version, len(self.sections), 0)
        for i, (sid, o, size, count) in enumerate(table):
            struct.pack_into("<4sIII", out, 16 + i * 16, sid, o, size, count)
        for o, data in blobs:
            out[o : o + len(data)] = data
        raw = bytes(out)
        stored = pack_bytes(raw) if compress else raw
        atomic_write(path, stored)
        self.raw_size = len(raw)
        self.stored_size = len(stored)
        return len(stored)

    def section_offset(self, sid):
        """Absolute offset a section will land at. Only valid once every section has been added."""
        header_size = 16 + 16 * len(self.sections)
        ofs = _align(header_size)
        for s, data, _count in self.sections:
            if s == sid.encode("ascii"):
                return ofs
            ofs = _align(ofs + len(data))
        raise KeyError(sid)
