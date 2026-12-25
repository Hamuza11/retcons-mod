"""Builds a playable data folder that fits a size budget (for example 128 MB).

The fitter does not touch the source folder. It copies a new folder with:
  - the UI files and support files (Lua addons, lists, configs);
  - one copy of each core pack, preferring the low-detail file (the engine falls back to it);
  - the low-detail version of a map when both versions exist, without the full-detail file;
  - GMod's own maps first (gm_construct, gm_flatgrass, gm_bigcity, gm_construct_13, then other gm_*);
  - extra props (low pack, index and icons) when the remaining space allows;
  - then as many other maps as fit, in maps.txt order (or alphabetical).
Every selected whole file is repacked with the hardest codec (RPKX/LZMA) when that makes it smaller.
Files already packed with RPKX are copied as they are, so `packdata` first makes this faster.
"""

import os
import re
import shutil
import tempfile

from . import packdata
from .pakpack import fmt_bytes, shrink_bytes
from .packdata import EXTRAS_PACKS, _check_data_dir
from .report import is_build_metadata

UI_FILES = ("ui.pak", "thumbs.pak")
CORE_PACKS = (
    ("props.low.ppak", "props.ppak"),
    ("npcs.low.pnpc", "npcs.pnpc"),
    ("sounds.low.psnd", "sounds.psnd"),
    ("vmodels.low.pvmd", "vmodels.pvmd"),
)
EXTRAS_LOW, EXTRAS_FULL = EXTRAS_PACKS
EXTRAS_IDX = "props_x.idx"
EXTRAS_ICONS = "props_x.icons"
CORE_MAPS = ("gm_construct", "gm_flatgrass", "gm_bigcity", "gm_construct_13")
MAP_FILE_RE = re.compile(r"^(?P<base>.+?)(?P<low>\.low)?\.(?P<kind>pmap|ppak|pnav)$")
HANDLED_TOP = ({name for pair in CORE_PACKS for name in pair} | set(UI_FILES)
               | {EXTRAS_LOW, EXTRAS_FULL, EXTRAS_IDX, EXTRAS_ICONS, "npcs.ps2.pnpc"})


def _maps_rank():
    """Map names in tools/maps.txt order (Garry's Mod first, then the games it was built from)."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "maps.txt")
    rank = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if line:
                    stem = os.path.splitext(os.path.basename(line.replace("\\", "/")))[0].lower()
                    rank.setdefault(stem, len(rank))
    except OSError:
        pass
    return rank


def scan_maps(data_dir):
    """{map base: {kind: (is_low, filename)}} for the map files in data/maps."""
    maps_dir = os.path.join(data_dir, "maps")
    groups = {}
    if not os.path.isdir(maps_dir):
        return groups
    for name in sorted(os.listdir(maps_dir)):
        m = MAP_FILE_RE.match(name)
        if not m:
            continue
        g = groups.setdefault(m.group("base"), {})
        kind, low = m.group("kind"), bool(m.group("low"))
        old = g.get(kind)
        if old is None or (low and not old[0]):
            g[kind] = (low, name)
    return groups


def _packed_file(path):
    with open(path, "rb") as f:
        data = f.read()
    return shrink_bytes(data)


def _compact_icons_file(path):
    """Compacted PXI2 bytes for an icons file, or None when it is missing."""
    if not os.path.isfile(path):
        return None
    tmp = tempfile.mkdtemp(prefix="fiticons_")
    try:
        shutil.copyfile(path, os.path.join(tmp, "props_x.icons"))
        packdata.compact_icons(tmp)
        with open(os.path.join(tmp, "props_x.icons"), "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _compact_thumbs_file(path):
    """Compacted PTH2 bytes for a thumbnails file, or None when it is missing."""
    if not os.path.isfile(path):
        return None
    tmp = tempfile.mkdtemp(prefix="fitthumbs_")
    try:
        shutil.copyfile(path, os.path.join(tmp, "thumbs.pak"))
        packdata.compact_thumbs(tmp)
        with open(os.path.join(tmp, "thumbs.pak"), "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _extras_entries(data_dir):
    """The low-detail extra-prop pack, index and icons, compacted as the engine's PXIX/PXI2 expect."""
    if not os.path.isfile(os.path.join(data_dir, EXTRAS_IDX)):
        return []
    low = os.path.join(data_dir, EXTRAS_LOW)
    full = os.path.join(data_dir, EXTRAS_FULL)
    if os.path.isfile(low):
        tier, pack_path, pack_rel = 0, low, EXTRAS_LOW
    elif os.path.isfile(full):
        tier, pack_path, pack_rel = 1, full, EXTRAS_FULL
    else:
        return []
    got = packdata._read_extras_index(data_dir)
    if got is None:
        return []
    header, entries = got
    with open(pack_path, "rb") as f:
        src_pack = f.read()
    out = bytearray()
    for e in entries:
        for t in (0, 1):
            off_key, size_key = packdata.PROPX_ENTRY_OFF[t], packdata.PROPX_ENTRY_SIZE[t]
            if t != tier:
                e[off_key] = 0
                e[size_key] = 0
                continue
            ofs, size = e[off_key], e[size_key]
            if not size:
                e[off_key] = e[size_key] = 0
                continue
            if ofs + size > len(src_pack):
                raise ValueError(f"{pack_rel}: props_x.idx points past the end of the file")
            packed = shrink_bytes(src_pack[ofs : ofs + size])
            out += b"\0" * ((-len(out)) % 64)
            e[off_key] = len(out)
            e[size_key] = len(packed)
            out += packed
    result = [(EXTRAS_IDX, packdata._extras_index_bytes(header, entries))]
    icons = _compact_icons_file(os.path.join(data_dir, EXTRAS_ICONS))
    if icons is not None:
        result.append((EXTRAS_ICONS, icons))
    result.append((pack_rel, bytes(out)))
    return result


def _map_entries(data_dir, group):
    """[(relative path, packed bytes)] for one map: low-detail files when both versions exist."""
    entries = []
    for kind in ("pmap", "ppak", "pnav"):
        got = group.get(kind)
        if not got:
            continue
        _low, name = got
        entries.append(("maps/" + name, _packed_file(os.path.join(data_dir, "maps", name))))
    return entries


def _write(out_dir, rel, data):
    dst = os.path.join(out_dir, *rel.split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(data)


def _support_files(data_dir, map_groups):
    """Files copied as they are: Lua, lists and configs. Saves, map containers and known packs are left out."""
    out = []
    map_files = {name for g in map_groups.values() for _low, name in g.values()}
    for root, dirs, files in os.walk(data_dir):
        rel_root = os.path.relpath(root, data_dir)
        rel_root = "" if rel_root == "." else rel_root.replace(os.sep, "/")
        if not rel_root:
            dirs[:] = sorted(d for d in dirs if d != "saves")
        else:
            dirs.sort()
        for name in sorted(files):
            if is_build_metadata(name):
                continue  # manifests and the build cache stay on the PC
            rel = f"{rel_root}/{name}" if rel_root else name
            if not rel_root and name in HANDLED_TOP:
                continue
            if rel_root == "maps" and name in map_files:
                continue
            if rel_root == "maps" and MAP_FILE_RE.match(name):
                continue
            out.append((rel, os.path.join(root, name), os.path.getsize(os.path.join(root, name))))
    return out


def _priority(base, rank):
    if base in CORE_MAPS:
        return (0, CORE_MAPS.index(base), base)
    if base.startswith("gm_"):
        return (1, 0, base)
    if base in rank:
        return (2, rank[base], base)
    return (3, 0, base)


def fit_data(data_dir, out_dir, budget_bytes, log=print, with_extras=False):
    """Creates out_dir with as much of the primary data as fits budget_bytes. Returns a summary dict.

    Extra props from the other games are optional: pass with_extras=True to include the low-detail
    pack, index and icons when they fit.
    """
    _check_data_dir(data_dir)
    if budget_bytes <= 0:
        raise ValueError("the budget must be more than 0 MB")
    src = os.path.abspath(data_dir)
    out = os.path.abspath(out_dir)
    if out == src or out.startswith(src + os.sep) or src.startswith(out + os.sep):
        raise ValueError(f"{out_dir}: the output folder must be outside the source data folder")
    if os.path.exists(out):
        if not os.path.isdir(out) or os.listdir(out):
            raise ValueError(f"{out_dir}: output folder already exists and is not empty")
    else:
        os.makedirs(out)

    log(f"Building a data folder that fits {fmt_bytes(budget_bytes, 2)} ({budget_bytes} bytes)")
    map_groups = scan_maps(src)
    support = _support_files(src, map_groups)

    core_entries = []
    for name in UI_FILES:
        p = os.path.join(src, name)
        if not os.path.isfile(p):
            continue
        if name == "thumbs.pak":
            core_entries.append((name, _compact_thumbs_file(p)))
        else:
            core_entries.append((name, _packed_file(p)))
    for low, full in CORE_PACKS:
        p = os.path.join(src, low)
        rel = low
        if not os.path.isfile(p):
            p = os.path.join(src, full)
            rel = full
        if os.path.isfile(p):
            core_entries.append((rel, _packed_file(p)))

    support_bytes = sum(size for _r, _p, size in support)
    core_bytes = sum(len(data) for _r, data in core_entries)
    if support_bytes + core_bytes > budget_bytes:
        raise ValueError(
            f"the UI, support files and core packs need {fmt_bytes(support_bytes + core_bytes)} "
            f"after compression, more than the {fmt_bytes(budget_bytes)} budget")

    for rel, path, _size in support:
        dst = os.path.join(out, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(path, "rb") as fsrc, open(dst, "wb") as fdst:
            while True:
                chunk = fsrc.read(1 << 20)
                if not chunk:
                    break
                fdst.write(chunk)
    for rel, data in core_entries:
        _write(out, rel, data)
    used = support_bytes + core_bytes
    log(f"  {'UI and core packs':18s} {len(core_entries):3d} files {fmt_bytes(core_bytes):>9s}")
    log(f"  {'support files':18s} {len(support):3d} files {fmt_bytes(support_bytes):>9s}")

    selected_maps, skipped_maps = [], []
    extras_bytes = 0

    def try_add(label, entries, show=True):
        nonlocal used
        size = sum(len(data) for _r, data in entries)
        if used + size > budget_bytes:
            return False, size
        for rel, data in entries:
            _write(out, rel, data)
        used += size
        if show:
            log(f"  {label:18s} {len(entries):3d} files {fmt_bytes(size):>9s}")
        return True, size

    rank = _maps_rank()
    ordered = sorted(map_groups, key=lambda b: _priority(b, rank))
    core_maps = [b for b in ordered if b in CORE_MAPS or b.startswith("gm_")]

    # GMod's own maps first, each with its low-detail files only.
    core_map_names = []
    for base in core_maps:
        entries = _map_entries(src, map_groups[base])
        ok, _size = try_add("map " + base, entries, show=False)
        if ok:
            selected_maps.append(base)
            core_map_names.append(base)
        else:
            skipped_maps.append(base)
    if core_map_names:
        log(f"  {'GMod maps':18s} {len(core_map_names):3d} maps  {fmt_bytes(sum(_map_size(out, b) for b in core_map_names)):>9s}"
            f"  ({', '.join(core_map_names)})")

    # Extra props: the low-detail pack, index and spawn icons as one optional unit.
    if with_extras:
        extras_entries = _extras_entries(src)
        if extras_entries:
            ok, size = try_add("extra props", extras_entries)
            if ok:
                extras_bytes = size
            else:
                log(f"  {'extra props':18s} skipped (needs {fmt_bytes(size)}, {fmt_bytes(budget_bytes - used)} left)")

    # Remaining maps, in maps.txt order (then alphabetical), as many as fit.
    for base in ordered:
        if base in selected_maps or base in skipped_maps:
            continue
        entries = _map_entries(src, map_groups[base])
        ok, _size = try_add("map " + base, entries, show=False)
        if ok:
            selected_maps.append(base)
        else:
            skipped_maps.append(base)

    other_maps = [b for b in selected_maps if b not in core_map_names]
    if other_maps:
        log(f"  {'other maps':18s} {len(other_maps):3d} maps  {fmt_bytes(used - core_bytes - support_bytes - extras_bytes):>9s}")
    total = sum(os.path.getsize(os.path.join(r, n)) for r, _d, fs in os.walk(out) for n in fs)
    if total > budget_bytes:
        raise ValueError(f"internal error: output is {fmt_bytes(total)}, over {fmt_bytes(budget_bytes)}")
    log(f"  {'total':18s} {len(selected_maps):3d} maps {fmt_bytes(total):>9s} of {fmt_bytes(budget_bytes)}")
    log(f"  {len(skipped_maps)} map(s) left out because of the budget")
    return {"total": total, "budget": budget_bytes, "maps": selected_maps, "skipped_maps": skipped_maps,
            "core_bytes": core_bytes, "support_bytes": support_bytes, "extras_bytes": extras_bytes}


def _map_size(out_dir, base):
    """Bytes written for one map in the output folder."""
    maps_dir = os.path.join(out_dir, "maps")
    total = 0
    for name in os.listdir(maps_dir):
        m = MAP_FILE_RE.match(name)
        if m and m.group("base") == base:
            total += os.path.getsize(os.path.join(maps_dir, name))
    return total
