"""Storage tools: compact already-converted game data in place, and report its size on the Memory Stick.

`python3 -m bspconv packdata` repacks old data with the hardest codec (RPKX/LZMA): whole files,
blocks in props_x*.ppak, PXI2 icons and PTH2 thumbnails. Data written by 1.16.0 (raw) and 1.17.0
(RPKZ) is upgraded in place without converting the maps again. It is safe to run more than once:
files that are already compact are left as they are.

`python3 -m bspconv storage` shows, per group, how much space the data takes on the card and how
much compression saved.
"""

import os
import struct

from .pakpack import XHEADER, fmt_bytes, is_packed, pack_bytes, raw_size_of, shrink_bytes
from .report import atomic_write, is_build_metadata

WHOLE_SUFFIXES = (".pmap", ".ppak", ".pnpc", ".psnd", ".pvmd", ".pnav")
EXTRAS_PACKS = ("props_x.low.ppak", "props_x.ppak")
ICON_BYTES = 1024 + 64 * 64
THUMB_BYTES = 1024 + 128 * 128
PROPX_ENTRY = struct.Struct("<24s3h3hfHBB2I2I")  # 60 bytes, see psp/src/propx.h
PROPX_ENTRY_OFF = (11, 12)  # offset[0] = low pack, offset[1] = full pack
PROPX_ENTRY_SIZE = (13, 14)  # size[0] = low pack, size[1] = full pack


def _write_replace(path, data):
    atomic_write(path, data)


def _psnd2_sizes(data):
    """(raw, stored) of a PSN2 sound pack: unpacked PCM plus its tables against the file on card."""
    if len(data) < 32 or data[:4] != b"PSN2":
        return None
    count = struct.unpack_from("<I", data, 8)[0]
    if len(data) < 32 + count * 40:
        return None
    raw = 32 + count * 40
    for i in range(count):
        samples = struct.unpack_from("<I", data, 32 + i * 40 + 32)[0]
        raw += samples * 2
    return raw, len(data)


def _file_stats(path):
    """(raw, stored) for one whole file."""
    stored = os.path.getsize(path)
    with open(path, "rb") as f:
        hdr = f.read(XHEADER)
        if hdr[:4] == b"PSN2":
            with open(path, "rb") as f:
                got = _psnd2_sizes(f.read())
            if got:
                return got
    if is_packed(hdr):
        return raw_size_of(hdr), stored
    return stored, stored


# --- props_x extras packs -------------------------------------------------------------------------

def _read_extras_index(data_dir):
    path = os.path.join(data_dir, "props_x.idx")
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        idx = f.read()
    if len(idx) < 16 or idx[:4] != b"PXIX" or struct.unpack_from("<I", idx, 4)[0] != 1:
        raise ValueError(f"{path}: not a props_x.idx v1")
    count, ncat = struct.unpack_from("<II", idx, 8)
    hdr_size = 16 + 24 * ncat
    if len(idx) < hdr_size + count * PROPX_ENTRY.size:
        raise ValueError(f"{path}: cut short")
    entries = [list(PROPX_ENTRY.unpack_from(idx, hdr_size + i * PROPX_ENTRY.size)) for i in range(count)]
    return idx[:hdr_size], entries


def _extras_index_bytes(header, entries):
    return header + b"".join(PROPX_ENTRY.pack(*e) for e in entries)


def extras_sizes(data_dir):
    """(raw, stored) of the blobs in props_x*.ppak, from props_x.idx."""
    got = _read_extras_index(data_dir)
    if got is None:
        return 0, 0
    _header, entries = got
    packs = [os.path.join(data_dir, "props_x.low.ppak"), os.path.join(data_dir, "props_x.ppak")]
    files = []
    for p in packs:
        files.append(open(p, "rb") if os.path.isfile(p) else None)
    raw = stored = 0
    try:
        for e in entries:
            for t in (0, 1):
                f, ofs, size = files[t], e[PROPX_ENTRY_OFF[t]], e[PROPX_ENTRY_SIZE[t]]
                if f is None or not size:
                    continue
                f.seek(ofs)
                hdr = f.read(min(XHEADER, size))
                stored += size
                raw += raw_size_of(hdr) if is_packed(hdr) else size
    finally:
        for f in files:
            if f:
                f.close()
    return raw, stored


def compact_extras(data_dir, dry_run=False):
    """Packs every blob in props_x.low.ppak and props_x.ppak and rewrites props_x.idx offsets.

    Returns (before, after, changed_blobs) where before and after are the pack files' size on the card,
    or None when there are no extra props."""
    got = _read_extras_index(data_dir)
    if got is None:
        return None
    header, entries = got
    packs = [os.path.join(data_dir, "props_x.low.ppak"), os.path.join(data_dir, "props_x.ppak")]
    src = []
    for p in packs:
        with open(p, "rb") as f:
            src.append(f.read() if os.path.isfile(p) else None)
    before = sum(len(s) for s in src if s is not None)
    out = [bytearray(), bytearray()]
    changed = 0
    for e in entries:
        for t in (0, 1):
            ofs, size = e[PROPX_ENTRY_OFF[t]], e[PROPX_ENTRY_SIZE[t]]
            if not size:
                e[PROPX_ENTRY_SIZE[t]] = 0
                continue
            if src[t] is None:
                raise ValueError(f"{packs[t]}: missing, but props_x.idx lists models in it")
            if ofs + size > len(src[t]):
                raise ValueError(f"{packs[t]}: props_x.idx points past the end of the file")
            blob = src[t][ofs : ofs + size]
            packed = shrink_bytes(blob)
            if packed != blob:
                changed += 1
            buf = out[t]
            buf += b"\0" * ((-len(buf)) % 64)
            e[PROPX_ENTRY_OFF[t]] = len(buf)
            e[PROPX_ENTRY_SIZE[t]] = len(packed)
            buf += packed
    after = sum(len(out[t]) for t in (0, 1) if src[t] is not None and out[t]) if changed else before
    if changed and not dry_run:
        for t in (0, 1):
            if src[t] is not None:
                _write_replace(packs[t], bytes(out[t]))
        _write_replace(os.path.join(data_dir, "props_x.idx"), _extras_index_bytes(header, entries))
    return before, after, changed


# --- icons and thumbnails -------------------------------------------------------------------------

def _table_sizes(d, hdr_size, rec_size, blobs_ofs):
    """(raw, stored) of a table of {name..., u32 offset, u32 size} entries (offset at -8 bytes)."""
    count = struct.unpack_from("<I", d, 4)[0]
    raw = stored = 0
    for i in range(count):
        pos = hdr_size + i * rec_size
        ofs, size = struct.unpack_from("<II", d, pos + rec_size - 8)
        if ofs < blobs_ofs or ofs + size > len(d):
            raise ValueError("table entry points outside the file")
        blob = d[ofs : ofs + size]
        stored += size
        raw += raw_size_of(blob)
    return raw, stored


def icons_sizes(data_dir):
    path = os.path.join(data_dir, "props_x.icons")
    if not os.path.isfile(path):
        return 0, 0
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] == b"PXI2":
        return _table_sizes(d, 16, 8, 16 + 8 * struct.unpack_from("<I", d, 4)[0])
    if d[:4] != b"PXIC" or len(d) < 16:
        raise ValueError(f"{path}: not a PXIC or PXI2 icons file")
    count = struct.unpack_from("<I", d, 4)[0]
    return count * ICON_BYTES, min(len(d) - 16, count * ICON_BYTES)


def _compact_table_file(path, data, magic, rec_size, rec_pack, rec_unpack):
    """Rebuilds a PXI2/PTH2-style table+blobs file, upgrading each blob with shrink_bytes.

    rec_size is the table record size; rec_pack(name_bytes, offset, size) builds a record.
    Returns (data, changed) where data is the new file bytes, or the old bytes if nothing shrank.
    """
    count = struct.unpack_from("<I", data, 4)[0]
    table_end = 16 + rec_size * count
    if len(data) < table_end or data[:4] != magic:
        raise ValueError(f"{path}: damaged {magic.decode()} table")
    blobs = []
    changed = 0
    for i in range(count):
        rec = rec_unpack(data, 16 + i * rec_size)
        name, ofs, size = rec[0], rec[1], rec[2]
        if ofs < table_end or ofs + size > len(data):
            raise ValueError(f"{path}: entry {i} points outside the file")
        blob = data[ofs : ofs + size]
        new_blob = shrink_bytes(blob)
        if new_blob != blob:
            changed += 1
        blobs.append((name, new_blob))
    if not changed:
        return data, 0
    out = struct.pack("<4sIII", magic, count, 0, 0)
    ofs = table_end
    table = bytearray()
    for name, blob in blobs:
        table += rec_pack(name, ofs, len(blob))
        ofs += len(blob)
    return out + table + b"".join(b for _n, b in blobs), changed


def compact_icons(data_dir, dry_run=False):
    """PXIC (fixed-size raw icons) -> PXI2, and PXI2 blobs upgraded to the hardest codec.

    Returns (before, after, changed_icons) with the file's size on the card."""
    path = os.path.join(data_dir, "props_x.icons")
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] == b"PXI2":
        new_d, changed = _compact_table_file(
            path, d, b"PXI2", 8,
            lambda _name, ofs, size: struct.pack("<II", ofs, size),
            lambda buf, pos: (None, *struct.unpack_from("<II", buf, pos)))
        if changed and not dry_run:
            _write_replace(path, new_d)
        return len(d), len(new_d), changed
    if d[:4] != b"PXIC" or len(d) < 16:
        raise ValueError(f"{path}: not a PXIC or PXI2 icons file")
    count = struct.unpack_from("<I", d, 4)[0]
    if len(d) < 16 + count * ICON_BYTES:
        raise ValueError(f"{path}: cut short ({count} icons expected)")
    blobs = []
    changed = 0
    for i in range(count):
        raw = d[16 + i * ICON_BYTES : 16 + (i + 1) * ICON_BYTES]
        blob = pack_bytes(raw)
        if len(blob) < len(raw):
            changed += 1
        blobs.append(blob)
    if not changed:
        return len(d), len(d), 0
    new_d = struct.pack("<4sIII", b"PXI2", count, 0, 0)
    ofs = 16 + 8 * count
    table = bytearray()
    for blob in blobs:
        table += struct.pack("<II", ofs, len(blob))
        ofs += len(blob)
    new_d += table + b"".join(blobs)
    if not dry_run:
        _write_replace(path, new_d)
    return len(d), len(new_d), changed


def thumbs_sizes(data_dir):
    path = os.path.join(data_dir, "thumbs.pak")
    if not os.path.isfile(path):
        return 0, 0
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] == b"PTH2":
        return _table_sizes(d, 16, 40, 16 + 40 * struct.unpack_from("<I", d, 4)[0])
    if d[:4] != b"PTHB" or len(d) < 16:
        raise ValueError(f"{path}: not a PTHB or PTH2 thumbnail file")
    count = struct.unpack_from("<I", d, 4)[0]
    return count * THUMB_BYTES, min(len(d) - 16, count * THUMB_BYTES)


def compact_thumbs(data_dir, dry_run=False):
    """PTHB (fixed-size raw thumbnails) -> PTH2, and PTH2 blobs upgraded to the hardest codec.

    Returns (before, after, changed_thumbnails) with the file's size on the card."""
    path = os.path.join(data_dir, "thumbs.pak")
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] == b"PTH2":
        new_d, changed = _compact_table_file(
            path, d, b"PTH2", 40,
            lambda name, ofs, size: struct.pack("<32sII", name, ofs, size),
            lambda buf, pos: (struct.unpack_from("<32s", buf, pos)[0], *struct.unpack_from("<II", buf, pos + 32)))
        if changed and not dry_run:
            _write_replace(path, new_d)
        return len(d), len(new_d), changed
    if d[:4] != b"PTHB" or len(d) < 16:
        raise ValueError(f"{path}: not a PTHB or PTH2 thumbnails file")
    count = struct.unpack_from("<I", d, 4)[0]
    if len(d) < 16 + count * 36:
        raise ValueError(f"{path}: cut short")
    recs = []
    changed = 0
    for i in range(count):
        name, ofs = struct.unpack_from("<32sI", d, 16 + i * 36)
        if ofs + THUMB_BYTES > len(d):
            raise ValueError(f"{path}: thumbnail {i} points outside the file")
        raw = d[ofs : ofs + THUMB_BYTES]
        blob = pack_bytes(raw)
        if len(blob) < len(raw):
            changed += 1
        recs.append((name, blob))
    if not changed:
        return len(d), len(d), 0
    new_d = struct.pack("<4sIII", b"PTH2", count, 0, 0)
    ofs = 16 + 40 * count
    table = bytearray()
    for name, blob in recs:
        table += struct.pack("<32sII", name, ofs, len(blob))
        ofs += len(blob)
    new_d += table + b"".join(b for _n, b in recs)
    if not dry_run:
        _write_replace(path, new_d)
    return len(d), len(new_d), changed


# --- whole files and the commands -----------------------------------------------------------------

def is_whole_file(name):
    if name in EXTRAS_PACKS or name in ("props_x.icons", "thumbs.pak", "props_x.idx"):
        return False
    return name == "ui.pak" or name.endswith(WHOLE_SUFFIXES)


def compact_whole_file(path, dry_run=False):
    """(before, after, changed): repacks a whole-file container with the hardest codec when smaller."""
    with open(path, "rb") as f:
        data = f.read()
    packed = shrink_bytes(data)
    if len(packed) >= len(data):
        return len(data), len(data), False
    if not dry_run:
        _write_replace(path, packed)
    return len(data), len(packed), True


def _report_totals(title, before, after, count, log):
    saved = 100.0 * (before - after) / before if before else 0.0
    word = "file:" if count == 1 else "files:"
    log(f"  {title:16s} {count:4d} {word:6s} {fmt_bytes(before):>9s} -> {fmt_bytes(after):>9s}  ({saved:.0f}% less)")


DATA_SUFFIXES = (".pmap", ".ppak", ".pnav", ".pnpc", ".psnd", ".pvmd")
DATA_FILES = ("ui.pak", "thumbs.pak", "props_x.idx", "props_x.icons")


def _has_game_data(data_dir):
    """True when the folder holds at least one game data file, not only lists and configs."""
    for _root, _dirs, files in os.walk(data_dir):
        for name in files:
            if name in DATA_FILES or name.endswith(DATA_SUFFIXES):
                return True
    return False


def _check_data_dir(data_dir):
    if not os.path.isdir(data_dir):
        raise ValueError(f"{data_dir}: no such data folder")
    if os.path.isfile(os.path.join(data_dir, "EBOOT.PBP")) and os.path.isdir(os.path.join(data_dir, "data")):
        raise ValueError(f"{data_dir}: that is the game folder, not its data folder; use {os.path.join(data_dir, 'data')}")
    if not _has_game_data(data_dir):
        raise ValueError(f"{data_dir}: no game data found (expected ui.pak, prop packs or maps); check the --data path")


def compact_data(data_dir, dry_run=False, log=print):
    """Compresses already-converted data in place. Returns a dict of totals.

    Each row shows the size on the card before -> after this run, so a second run shows 0% and
    changes no files.
    """
    _check_data_dir(data_dir)
    log(f"Compacting {data_dir}{' (dry run: nothing is written)' if dry_run else ''}")
    whole = {}  # group name -> [before, after, file count]
    changed = 0
    for root, _dirs, files in os.walk(data_dir):
        for name in sorted(files):
            if not is_whole_file(name):
                continue
            path = os.path.join(root, name)
            before, after, did = compact_whole_file(path, dry_run)
            key = _group_of(os.path.relpath(path, data_dir))
            g = whole.setdefault(key, [0, 0, 0])
            g[0] += before
            g[1] += after
            g[2] += 1
            changed += int(did)
    for key in ("maps", "UI", "prop packs", "NPCs", "sounds", "viewmodels", "other"):
        if key in whole:
            _report_totals(key, *whole[key], log)

    total_before = sum(g[0] for g in whole.values())
    total_after = sum(g[1] for g in whole.values())
    for title, fn in (("extra props", compact_extras), ("props_x.icons", compact_icons),
                      ("thumbs.pak", compact_thumbs)):
        got = fn(data_dir, dry_run)
        if got is None:
            continue
        before, after, n = got
        if title == "extra props":
            files = sum(os.path.isfile(os.path.join(data_dir, p)) for p in EXTRAS_PACKS)
        else:
            files = 1
        _report_totals(title, before, after, files, log)
        total_before += before
        total_after += after
        changed += n

    saved = 100.0 * (total_before - total_after) / total_before if total_before else 0.0
    log(f"  {'total':16s}          {fmt_bytes(total_before):>9s} -> {fmt_bytes(total_after):>9s}  ({saved:.0f}% less)")
    log(f"  {changed} file(s)/blob(s) {'would be ' if dry_run else ''}compressed")
    return {"before": total_before, "after": total_after, "changed": changed}


# --- storage report ---------------------------------------------------------------------------------

def _group_of(rel):
    name = os.path.basename(rel)
    if rel.startswith("maps" + os.sep):
        return "maps"
    if name in EXTRAS_PACKS or name in ("props_x.icons", "props_x.idx"):
        return "extra props"
    if name in ("thumbs.pak", "ui.pak"):
        return "UI"
    if name.startswith("props") and name.endswith(".ppak"):
        return "prop packs"
    if name.startswith("npcs") and name.endswith(".pnpc"):
        return "NPCs"
    if name.startswith("sounds") and name.endswith(".psnd"):
        return "sounds"
    if name.startswith("vmodels") and name.endswith(".pvmd"):
        return "viewmodels"
    if name.endswith(".pnav"):
        return "maps"
    return "other"


def storage_report(data_dir, log=print):
    """Prints data size on the Memory Stick, before and after compression. Returns the totals."""
    _check_data_dir(data_dir)
    files = []
    for root, _dirs, names in os.walk(data_dir):
        for name in names:
            if is_build_metadata(name):
                continue
            files.append(os.path.relpath(os.path.join(root, name), data_dir))
    groups = {}

    def add(key, raw, stored, count=1):
        g = groups.setdefault(key, [0, 0, 0])
        g[0] += raw
        g[1] += stored
        g[2] += count

    for rel in sorted(files):
        path = os.path.join(data_dir, rel)
        name = os.path.basename(rel)
        key = _group_of(rel)
        if name in EXTRAS_PACKS:
            continue  # counted once, below, from props_x.idx
        if rel == "props_x.icons":
            add(key, *icons_sizes(data_dir))
        elif rel == "thumbs.pak":
            if os.path.isfile(path):
                add(key, *thumbs_sizes(data_dir))
        else:
            add(key, *_file_stats(path))
    if os.path.isfile(os.path.join(data_dir, "props_x.idx")):
        n = sum(os.path.isfile(os.path.join(data_dir, p)) for p in EXTRAS_PACKS)
        if n:
            add("extra props", *extras_sizes(data_dir), count=n)
    raw_total = sum(g[0] for g in groups.values())
    stored_total = sum(g[1] for g in groups.values())
    log(f"Storage in {data_dir}:")
    log(f"  {'group':14s} {'files':>5s} {'on card':>10s} {'uncompressed':>13s} {'saved':>7s}")
    for key, (raw, stored, count) in sorted(groups.items(), key=lambda kv: -kv[1][1]):
        saved = 100.0 * (raw - stored) / raw if raw else 0.0
        log(f"  {key:14s} {count:5d} {fmt_bytes(stored):>10s} {fmt_bytes(raw):>13s} {saved:6.0f}%")
    saved = 100.0 * (raw_total - stored_total) / raw_total if raw_total else 0.0
    log(f"  {'total':14s} {sum(g[2] for g in groups.values()):5d} {fmt_bytes(stored_total):>10s} {fmt_bytes(raw_total):>13s} {saved:6.0f}%")
    return {"raw": raw_total, "stored": stored_total, "files": sum(g[2] for g in groups.values())}
