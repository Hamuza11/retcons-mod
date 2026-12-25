"""Strict BSP header and lump reader for Source (v19-21) and GoldSrc (v30) maps.

The old `bsp.py` parser uses this header to reject truncated or out-of-range
lumps before any record is read. LZMA-compressed Source lumps are checked
against both their declared sizes.
"""

import lzma
import struct

from .errors import SourceFormatError

SOURCE_HEADER_SIZE = 8 + 64 * 16
SOURCE_HEADER_WITH_REVISION = SOURCE_HEADER_SIZE + 4
GOLDSRC_HEADER_SIZE = 4 + 15 * 8


class BspHeaderError(SourceFormatError):
    """A BSP header or lump table is truncated or has bad offsets/counts."""


def _lzma_decompress(data, expected_size, path, label):
    if expected_size <= 0:
        raise BspHeaderError(f"{path}: {label} LZMA lump has an invalid unpacked size {expected_size}")
    if len(data) < 17:
        raise BspHeaderError(f"{path}: {label} LZMA header is truncated")
    actual, packed = struct.unpack_from("<II", data, 4)
    if actual != expected_size:
        raise BspHeaderError(f"{path}: {label} LZMA header size {actual} does not match lump size {expected_size}")
    if packed > len(data) - 17:
        raise BspHeaderError(f"{path}: {label} LZMA stream is truncated")
    props = data[12:17]
    byte = props[0]
    if byte >= 9 * 5 * 5:
        raise BspHeaderError(f"{path}: {label} LZMA properties are invalid")
    lc = byte % 9
    rest = byte // 9
    lp = rest % 5
    pb = rest // 5
    dict_size = struct.unpack_from("<I", props, 1)[0]
    filters = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size, "lc": lc, "lp": lp, "pb": pb}]
    try:
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters)
        out = dec.decompress(data[17 : 17 + packed], max_length=expected_size)
    except lzma.LZMAError as exc:
        raise BspHeaderError(f"{path}: {label} LZMA lump is corrupt: {exc}") from exc
    if len(out) != expected_size:
        raise BspHeaderError(f"{path}: {label} LZMA lump decoded to {len(out)} bytes, expected {expected_size}")
    return out


class BspHeader:
    """Validated Source BSP header, lump table and lump access."""

    def __init__(self, raw, path="<bsp>"):
        self.raw = bytes(raw)
        self.path = path
        if len(self.raw) < SOURCE_HEADER_WITH_REVISION:
            raise BspHeaderError(f"{path}: BSP header is truncated ({len(self.raw)} bytes)")
        ident, version = struct.unpack_from("<4si", self.raw, 0)
        if ident != b"VBSP":
            raise BspHeaderError(f"{path}: not a Source BSP (ident {ident!r})")
        if not 19 <= version <= 21:
            raise BspHeaderError(f"{path}: unsupported BSP version {version}")
        self.version = version
        self.lumps = []
        for i in range(64):
            ofs, length, lump_version, fourcc = struct.unpack_from("<iii4s", self.raw, 8 + i * 16)
            if length < 0 or ofs < 0:
                raise BspHeaderError(f"{path}: lump {i} has negative offset/length ({ofs}, {length})")
            if length and ofs + length > len(self.raw):
                raise BspHeaderError(
                    f"{path}: lump {i} range {ofs}+{length} is outside the {len(self.raw)}-byte file")
            if not length and ofs > len(self.raw):
                raise BspHeaderError(f"{path}: empty lump {i} offset {ofs} is outside the file")
            self.lumps.append((ofs, length, lump_version, fourcc))
        self.revision = struct.unpack_from("<i", self.raw, 8 + 64 * 16)[0]

    def lump_version(self, idx):
        return self.lumps[idx][2]

    def lump(self, idx):
        ofs, length, _version, fourcc = self.lumps[idx]
        data = self.raw[ofs : ofs + length]
        expected = struct.unpack("<i", fourcc)[0]
        if expected and data[:4] == b"LZMA":
            return _lzma_decompress(data, expected, self.path, f"lump {idx}")
        if expected and length:
            # Compressed flag set without an LZMA stream is accepted only when the size matches.
            if expected != length:
                raise BspHeaderError(f"{self.path}: lump {idx} claims {expected} unpacked bytes but is not LZMA")
        return data


class GoldsrcHeader:
    """Validated GoldSrc BSP v30 header and 15-lump table."""

    def __init__(self, raw, path="<bsp>"):
        self.raw = bytes(raw)
        self.path = path
        if len(self.raw) < GOLDSRC_HEADER_SIZE:
            raise BspHeaderError(f"{path}: GoldSrc BSP header is truncated ({len(self.raw)} bytes)")
        self.version = struct.unpack_from("<i", self.raw, 0)[0]
        if self.version != 30:
            raise BspHeaderError(f"{path}: not a Half-Life BSP (version {self.version})")
        self.lumps = []
        for i in range(15):
            ofs, length = struct.unpack_from("<ii", self.raw, 4 + i * 8)
            if length < 0 or ofs < 0 or (length and ofs + length > len(self.raw)) or (not length and ofs > len(self.raw)):
                raise BspHeaderError(f"{path}: GoldSrc lump {i} range {ofs}+{length} is outside the file")
            self.lumps.append((ofs, length))

    def lump(self, idx):
        ofs, length = self.lumps[idx]
        return self.raw[ofs : ofs + length]


def read_source_header(raw, path="<bsp>"):
    return BspHeader(raw, path)


def read_goldsrc_header(raw, path="<bsp>"):
    return GoldsrcHeader(raw, path)


__all__ = [
    "BspHeader", "BspHeaderError", "GoldsrcHeader", "SOURCE_HEADER_SIZE",
    "read_goldsrc_header", "read_source_header",
]
