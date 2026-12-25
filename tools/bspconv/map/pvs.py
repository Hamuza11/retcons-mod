"""Potentially visible set rows, spatial bit order and row verification."""

import struct
from collections import defaultdict
from dataclasses import dataclass


def code_rows(data, row_bytes, count):
    """PVSZ / SPVZ: visibility rows run-length coded, as the game unpacks them (map.c coded_row): a uint32 offset
    per row, then the codes, where 0x00 n / 0xFF n stand for n of those bytes. Rows that are the same are kept
    once (in an open map like gm_bigcity most of them see nearly everything, and its 7 MB table becomes 2-3)."""
    head = bytearray(4 * count)
    body = bytearray()
    seen = {}
    for c in range(count):
        row = bytes(data[c * row_bytes:(c + 1) * row_bytes])
        ofs = seen.get(row)
        if ofs is None:
            ofs = 4 * count + len(body)
            seen[row] = ofs
            i = 0
            while i < len(row):
                b = row[i]
                if b in (0x00, 0xFF):
                    j = i
                    while j < len(row) and row[j] == b and j - i < 255:
                        j += 1
                    body += bytes((b, j - i))
                    i = j
                else:
                    body.append(b)
                    i += 1
        struct.pack_into("<I", head, 4 * c, ofs)
    return bytes(head + body)


def decode_rows(coded, row_bytes, count):
    """Decodes coded visibility rows back to fixed-width rows. Raises ValueError on bad data."""
    if row_bytes < 0 or count < 0:
        raise ValueError("PVS row size and count must not be negative")
    if count == 0:
        return b""
    if len(coded) < 4 * count:
        raise ValueError("PVS row table is truncated")
    if row_bytes == 0:
        return b""
    rows = bytearray()
    for c in range(count):
        ofs = struct.unpack_from("<I", coded, 4 * c)[0]
        if ofs < 4 * count or ofs >= len(coded):
            raise ValueError(f"PVS row {c} has offset {ofs} outside the row data")
        pos = ofs
        row = bytearray()
        while len(row) < row_bytes:
            if pos >= len(coded):
                raise ValueError(f"PVS row {c} is truncated")
            b = coded[pos]
            pos += 1
            if b in (0x00, 0xFF):
                if pos >= len(coded):
                    raise ValueError(f"PVS row {c} has a truncated run")
                run = coded[pos]
                pos += 1
                if run == 0:
                    raise ValueError(f"PVS row {c} has a zero-length run")
                if len(row) + run > row_bytes:
                    raise ValueError(f"PVS row {c} run passes the row end")
                row.extend(bytes((b,)) * run)
            else:
                row.append(b)
        rows.extend(row)
    return bytes(rows)


def spatial_pvs_map(batches):
    """Maps batch index -> PVS bit position, ordered by cell Morton code then material.

    Batches stay in texture order for drawing, but visibility bits are stored in spatial order so
    nearby cells sit in the same words and coded rows compress with long runs."""
    def coord(v):
        return min(65535, max(0, int(v) + 32768))

    def morton(cell):
        x, y, z = (coord(c) for c in (cell or (0, 0, 0)))
        code = 0
        for bit in range(16):
            code |= ((x >> bit) & 1) << (3 * bit)
            code |= ((y >> bit) & 1) << (3 * bit + 1)
            code |= ((z >> bit) & 1) << (3 * bit + 2)
        return code

    order = sorted(range(len(batches)), key=lambda i: (morton(getattr(batches[i], "cell", None)), batches[i].mat))
    pvs_bit = [0] * len(batches)
    for pos, bi in enumerate(order):
        pvs_bit[bi] = pos
    return pvs_bit


def visible_batches(coded, row_bytes, count, pvs_bit):
    """Decodes coded rows through PVSM into the set of visible batch indices for every cluster."""
    num_batches = len(pvs_bit)
    if num_batches == 0:
        if row_bytes not in (0,):
            raise ValueError("PVS row size is non-zero with no batches")
        rows = decode_rows(coded, row_bytes, count)
        if rows:
            raise ValueError("PVS rows are not empty with no batches")
        return [set() for _ in range(count)]
    if row_bytes != ((num_batches + 31) // 32) * 4:
        raise ValueError(f"PVS row size {row_bytes} does not match {num_batches} batches")
    inverse = [None] * num_batches
    for bi, bit in enumerate(pvs_bit):
        if not isinstance(bit, int) or not 0 <= bit < num_batches or inverse[bit] is not None:
            raise ValueError(f"PVSM bit map is not a permutation of 0..{num_batches - 1}")
        inverse[bit] = bi
    rows = decode_rows(coded, row_bytes, count)
    words = row_bytes // 4
    out = []
    for c in range(count):
        row = rows[c * row_bytes:(c + 1) * row_bytes]
        values = struct.unpack(f"<{words}I", row)
        visible = set()
        for wi, word in enumerate(values):
            bits = word
            while bits:
                low = bits & -bits
                bit = wi * 32 + (low.bit_length() - 1)
                bits ^= low
                if bit >= num_batches:
                    raise ValueError(f"PVS row {c} sets out-of-range batch bit {bit}")
                visible.add(inverse[bit])
        out.append(visible)
    return out


def verify_pvs_rows(coded, row_bytes, count, pvs_bit, expected_sets, label="PVS"):
    """Raises ValueError unless every coded row decodes to the expected visible batch set."""
    expected_sets = list(expected_sets)
    if len(expected_sets) != count:
        raise ValueError(f"{label}: expected {count} cluster sets, got {len(expected_sets)}")
    got = visible_batches(coded, row_bytes, count, pvs_bit)
    for c, (have, want) in enumerate(zip(got, expected_sets)):
        want = set(want)
        if have != want:
            missing = sorted(want - have)
            extra = sorted(have - want)
            raise ValueError(f"{label}: cluster {c} visible batch mismatch "
                             f"(missing {missing[:8]}, extra {extra[:8]})")
    return True


def expected_visible_batches(bsp, batches):
    """Independent source-cluster calculation of visible batches, used to check packed PVS rows."""
    out = []
    for c in range(bsp.num_clusters()):
        visible_clusters = bsp.cluster_pvs(c) or set()
        out.append({bi for bi, b in enumerate(batches)
                    if set(getattr(b, "clusters", ()) or ()) & visible_clusters})
    return out


@dataclass
class PvsRows:
    data: bytes       # fixed-width rows, one per cluster
    coded: bytes      # PVSZ / SPVZ coded rows
    pvs_bit: list     # batch index -> spatial bit position (PVSM)
    row_bytes: int
    row_words: int
    num_clusters: int
    expected: list    # expected visible batch set per cluster
    counts: list      # number of visible batches per cluster


def build_pvs(bsp, batches, pvs_bit=None):
    """Builds fixed-width PVS rows over a stable batch order and their spatial bit map."""
    num_clusters = bsp.num_clusters()
    if num_clusters < 0:
        raise ValueError(f"{getattr(bsp, 'path', '<bsp>')}: negative cluster count {num_clusters}")
    if pvs_bit is None:
        pvs_bit = spatial_pvs_map(batches)
    if len(pvs_bit) != len(batches):
        raise ValueError("PVSM length does not match the batch count")
    row_words = (len(batches) + 31) // 32
    row_bytes = row_words * 4
    cluster_batches = defaultdict(list)
    for bi, b in enumerate(batches):
        for c in getattr(b, "clusters", ()) or ():
            if isinstance(c, int) and 0 <= c < num_clusters:
                cluster_batches[c].append(bi)
    data = bytearray()
    counts = []
    for c in range(num_clusters):
        row = [0] * row_words
        seen = set()
        for vc in bsp.cluster_pvs(c) or set():
            for bi in cluster_batches.get(vc, ()):
                if bi not in seen:
                    seen.add(bi)
                    bit = pvs_bit[bi]
                    row[bit >> 5] |= 1 << (bit & 31)
        counts.append(len(seen))
        data += struct.pack(f"<{row_words}I", *row)
    raw = bytes(data)
    return PvsRows(raw, code_rows(raw, row_bytes, num_clusters), list(pvs_bit), row_bytes,
                   row_words, num_clusters, expected_visible_batches(bsp, batches), counts)
