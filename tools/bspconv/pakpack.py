"""Transparent packing for the game's data files (.pmap, .ppak, .pnpc, .psnd, .pvmd, .pnav, ui.pak).

Two containers are written; the engine reads both, and raw files too. `pack_bytes` tries the
hardest compression first and keeps whichever of LZMA, zlib or raw is smallest.

RPKX (LZMA1, 24-byte header; the default for 1.18.0 and later):
  offset 0   char magic[4] "RPKX"
  offset 4   uint32 raw_size          size after unpacking
  offset 8   uint32 raw_crc32         zlib CRC-32 of the unpacked bytes
  offset 12  uint32 flags             0
  offset 16  uint8 lzma_props[5]      LZMA1 lc/lp/pb byte and dictionary size
  offset 21  uint8 reserved[3]        0
  offset 24  raw LZMA1 stream, ending with an end marker

RPKZ (zlib, 16-byte header; written by 1.17.0 and kept for small blobs where it wins):
  offset 0   char magic[4] "RPKZ"
  offset 4   uint32 raw_size
  offset 8   uint32 raw_crc32
  offset 12  uint32 flags (0)
  offset 16  zlib stream (RFC 1950)

Files that do not get smaller stay raw. The decoder is psp/src/pakz.c plus psp/src/lzma/:
the LZMA stream is decoded straight into the destination buffer, which is also its dictionary,
so it needs no separate dictionary allocation. Keep the two sides in sync.
"""

import lzma
import os
import struct
import zlib

MAGIC = b"RPKZ"
HEADER = 16
XMAGIC = b"RPKX"
XHEADER = 24
XPROPS = 5
FLAGS = 0
LZMA_LC = 3
LZMA_LP = 0
LZMA_PB = 2
LZMA_DICT_MIN = 1 << 12
LZMA_DICT_MAX = 16 << 20  # 16 MB; matches the largest dictionary pack_bytes asks liblzma for


def _dict_for(raw_size):
    """Smallest power-of-two dictionary that covers the input, from 4 KB up to 16 MB."""
    d = LZMA_DICT_MIN
    while d < raw_size and d < LZMA_DICT_MAX:
        d <<= 1
    return d


def _lzma_props(dict_size):
    return bytes([(LZMA_PB * 5 + LZMA_LP) * 9 + LZMA_LC]) + struct.pack("<I", dict_size)


def _parse_lzma_props(props):
    byte = props[0]
    if byte >= 9 * 5 * 5:
        raise ValueError("RPKX: bad LZMA properties")
    lc = byte % 9
    rest = byte // 9
    pb = rest // 5
    lp = rest % 5
    dict_size = struct.unpack_from("<I", props, 1)[0]
    return {"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": dict_size}


def is_packed(blob):
    return ((len(blob) >= HEADER and blob[:4] == MAGIC)
            or (len(blob) >= XHEADER and blob[:4] == XMAGIC))


def is_deep_packed(blob):
    return len(blob) >= XHEADER and blob[:4] == XMAGIC


def raw_size_of(blob):
    """Unpacked size of a packed blob, or its size if it is raw."""
    if len(blob) >= HEADER and blob[:4] == MAGIC:
        return struct.unpack_from("<I", blob, 4)[0]
    if len(blob) >= XHEADER and blob[:4] == XMAGIC:
        return struct.unpack_from("<I", blob, 4)[0]
    return len(blob)


def pack_zlib(data, level=9):
    """An RPKZ container for data, or data unchanged when zlib would not make it smaller."""
    data = bytes(data)
    if is_packed(data):
        return data
    payload = zlib.compress(data, level)
    if len(payload) + HEADER >= len(data):
        return data
    return MAGIC + struct.pack("<III", len(data), zlib.crc32(data) & 0xFFFFFFFF, FLAGS) + payload


def pack_lzma(data, preset=9 | lzma.PRESET_EXTREME):
    """An RPKX container for data, or data unchanged when LZMA would not make it smaller."""
    data = bytes(data)
    if is_packed(data):
        return data
    dict_size = _dict_for(len(data))
    filters = [{"id": lzma.FILTER_LZMA1, "preset": preset, "dict_size": dict_size,
                "lc": LZMA_LC, "lp": LZMA_LP, "pb": LZMA_PB}]
    payload = lzma.compress(data, format=lzma.FORMAT_RAW, filters=filters)
    if len(payload) + XHEADER >= len(data):
        return data
    header = XMAGIC + struct.pack("<III", len(data), zlib.crc32(data) & 0xFFFFFFFF, FLAGS)
    header += _lzma_props(dict_size) + b"\0\0\0"
    return header + payload


def pack_bytes(data, level=9):
    """The smallest packed container for data (RPKX or RPKZ), or data unchanged when neither wins."""
    data = bytes(data)
    if is_packed(data):
        return data
    best = pack_zlib(data, level)
    hard = pack_lzma(data)
    if len(hard) < len(best):
        best = hard
    if len(best) >= len(data):
        return data
    return best


def unpack_bytes(blob):
    """The bytes inside an RPKX/RPKZ container (raw blobs come back unchanged). Checks size and CRC-32."""
    blob = bytes(blob)
    if len(blob) >= HEADER and blob[:4] == MAGIC:
        if len(blob) < HEADER:
            raise ValueError("RPKZ: short header")
        raw_size, crc, flags = struct.unpack_from("<III", blob, 4)
        if flags != FLAGS:
            raise ValueError(f"RPKZ: unsupported flags {flags}")
        try:
            raw = zlib.decompress(blob[HEADER:])
        except zlib.error as e:
            raise ValueError(f"RPKZ: bad stream: {e}") from e
    elif len(blob) >= XHEADER and blob[:4] == XMAGIC:
        raw_size, crc, flags = struct.unpack_from("<III", blob, 4)
        if flags != FLAGS:
            raise ValueError(f"RPKX: unsupported flags {flags}")
        if blob[21:24] != b"\0\0\0":
            raise ValueError("RPKX: unsupported header bits")
        props = blob[16:16 + XPROPS]
        filt = _parse_lzma_props(props)
        if filt["dict_size"] == 0:
            raise ValueError("RPKX: bad dictionary size")
        try:
            raw = lzma.decompress(blob[XHEADER:], format=lzma.FORMAT_RAW, filters=[filt])
        except lzma.LZMAError as e:
            raise ValueError(f"RPKX: bad stream: {e}") from e
    else:
        return blob
    if len(raw) != raw_size:
        raise ValueError(f"packed data unpacked to {len(raw)} bytes, header says {raw_size}")
    if zlib.crc32(raw) & 0xFFFFFFFF != crc:
        raise ValueError("packed data: CRC-32 mismatch")
    return raw


def shrink_bytes(blob):
    """Repacks an RPKZ/raw blob with the hardest codec when that makes it smaller; RPKX blobs are kept."""
    blob = bytes(blob)
    if is_deep_packed(blob):
        return blob
    if len(blob) >= 4 and blob[:4] == b"PSN2":
        return blob  # sound pack: its PCM blobs are already packed one by one for random access
    raw = unpack_bytes(blob) if is_packed(blob) else blob
    packed = pack_bytes(raw)
    return packed if len(packed) < len(blob) else blob


def read_packed(path):
    """Reads a file and unpacks it if it is an RPKX/RPKZ container."""
    with open(path, "rb") as f:
        return unpack_bytes(f.read())


def packed_header(path):
    """(raw_size, stored_size) from the file's header; both are the file size when it is not packed."""
    stored = os.path.getsize(path)
    with open(path, "rb") as f:
        hdr = f.read(XHEADER)
    if len(hdr) >= XHEADER and hdr[:4] == XMAGIC:
        return struct.unpack_from("<I", hdr, 4)[0], stored
    if len(hdr) >= HEADER and hdr[:4] == MAGIC:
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
