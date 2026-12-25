#!/usr/bin/env python3
"""Self-test for the storage formats. Needs no Valve game data.

Run from the retcons-mod folder:
    python3 tools/tests/test_storage.py

It checks the RPKX (LZMA) and RPKZ (zlib) packers, PmapWriter's packed output, in-place compaction
(`packdata`, including upgrading 1.17.0 RPKZ files), the storage report and the budget fitter
(`fitdata`). When a C compiler, zlib and zlib.h are found it also compiles psp/src/pakz.c and the
LZMA decoder for the PC and checks the engine's decoders against the Python packer.
"""

import ctypes
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from bspconv import fitdata, packdata  # noqa: E402
from bspconv.pakpack import (HEADER, MAGIC, XHEADER, XMAGIC, is_deep_packed, is_packed,  # noqa: E402
                             pack_bytes, pack_lzma, pack_zlib, packed_header, raw_size, raw_size_of,
                             read_packed, shrink_bytes, unpack_bytes)
from bspconv.pmap import PmapWriter  # noqa: E402

ICON_BYTES = 1024 + 64 * 64
THUMB_BYTES = 1024 + 128 * 128


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def expect_error(fn, needle, msg):
    try:
        fn()
    except ValueError as e:
        check(needle in str(e), f"{msg}: wrong error: {e}")
        return
    raise AssertionError(f"{msg}: no error raised")


def pattern(tag, n):
    """n compressible bytes with a tag in them, so each blob unpacks to different data."""
    block = tag.encode("ascii") + b" 0123456789abcdef ghost data\n"
    return ((block * (n // len(block) + 1))[:n])


def mixed(tag, n):
    """n bytes where LZMA shines: repeated text mixed with structured byte runs."""
    out = bytearray()
    k = 0
    while len(out) < n:
        out += pattern(tag, 180) + bytes(range(256))[k : k + 97] + tag.encode("ascii") + b"\n"
        k = (k + 37) % 159
    return bytes(out[:n])


def random_bytes(n, seed=7):
    r = random.Random(seed)
    return bytes(r.randrange(256) for _ in range(n))


def snapshot(folder):
    out = {}
    for root, _dirs, files in os.walk(folder):
        for name in sorted(files):
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, folder)] = f.read()
    return out


def collect_logs():
    lines = []
    return lines, lambda msg: lines.append(str(msg))


# --- 1. packers ------------------------------------------------------------------------------------

def test_pakpack(tmp):
    raw = mixed("payload", 12000) + bytes(range(256)) * 8
    deep = pack_lzma(raw)
    check(is_packed(deep) and is_deep_packed(deep), "pack_lzma writes RPKX")
    check(len(deep) < len(raw), "RPKX blob is smaller")
    magic, raw_size_hdr, crc_hdr, flags = struct.unpack_from("<4sIII", deep, 0)
    check(magic == XMAGIC and raw_size_hdr == len(raw) and flags == 0, "RPKX header fields")
    check(crc_hdr == zlib.crc32(raw) & 0xFFFFFFFF, "RPKX header CRC-32")
    check(deep[16] < 9 * 5 * 5 and deep[21:24] == b"\0\0\0", "RPKX props and reserved bytes")
    check(unpack_bytes(deep) == raw, "unpack_bytes RPKX round trip")
    check(raw_size_of(deep) == len(raw), "raw_size_of RPKX")
    check(len(deep) + XHEADER > len(raw) or pack_lzma(deep) == deep, "packing a packed blob leaves it alone")

    old = pack_zlib(raw)
    check(is_packed(old) and not is_deep_packed(old), "pack_zlib writes RPKZ")
    check(old[:4] == MAGIC and unpack_bytes(old) == raw, "RPKZ round trip")
    check(pack_zlib(old) == old, "packing an RPKZ blob leaves it alone")

    best = pack_bytes(raw)
    check(is_packed(best), "pack_bytes chooses a packed container")
    check(len(best) == min(len(deep), len(old)), "pack_bytes keeps the smaller container")
    check(unpack_bytes(best) == raw, "pack_bytes round trip")
    check(pack_bytes(best) == best, "packing a best-packed blob leaves it alone")

    path = os.path.join(tmp, "a.pmap")
    with open(path, "wb") as f:
        f.write(deep)
    check(read_packed(path) == raw, "read_packed round trip")
    check(packed_header(path) == (len(raw), len(deep)), "packed_header RPKX")
    check(raw_size(path) == len(raw), "raw_size RPKX")

    # shrink_bytes upgrades RPKZ/raw to RPKX when that is smaller and leaves RPKX alone.
    check(is_deep_packed(shrink_bytes(old)) and unpack_bytes(shrink_bytes(old)) == raw, "RPKZ upgrades to RPKX")
    check(shrink_bytes(deep) == deep, "RPKX is not repacked")

    # Incompressible data stays raw.
    noise = random_bytes(1024)
    check(not is_packed(noise) and pack_bytes(noise) == noise, "incompressible data stays raw")
    check(unpack_bytes(noise) == noise and raw_size_of(noise) == len(noise), "raw pass-through")

    # RPKX damage checks.
    bad_crc = bytearray(deep)
    bad_crc[8] ^= 0x55
    expect_error(lambda: unpack_bytes(bytes(bad_crc)), "CRC-32", "RPKX CRC mismatch")
    bad_flags = bytearray(deep)
    bad_flags[12] = 1
    expect_error(lambda: unpack_bytes(bytes(bad_flags)), "flags", "RPKX flags check")
    bad_res = bytearray(deep)
    bad_res[22] = 1
    expect_error(lambda: unpack_bytes(bytes(bad_res)), "header bits", "RPKX reserved check")
    expect_error(lambda: unpack_bytes(deep[:-5]), "bad stream", "RPKX cut stream")
    expect_error(lambda: unpack_bytes(deep[:XHEADER]), "bad stream", "RPKX stream missing")
    bad_body = bytearray(deep)
    bad_body[-12] ^= 0x55
    expect_error(lambda: unpack_bytes(bytes(bad_body)), "", "RPKX damaged payload")
    check(unpack_bytes(noise[:HEADER - 1]) == noise[:HEADER - 1], "short non-RPKZ blob passes through")

    # RPKZ damage checks (old formats stay readable).
    bad_crc = bytearray(old)
    bad_crc[8] ^= 0x55
    expect_error(lambda: unpack_bytes(bytes(bad_crc)), "CRC-32", "RPKZ CRC mismatch")
    bad_flags = bytearray(old)
    bad_flags[12] = 1
    expect_error(lambda: unpack_bytes(bytes(bad_flags)), "flags", "RPKZ flags check")
    expect_error(lambda: unpack_bytes(old[:-5]), "bad stream", "RPKZ cut stream")
    expect_error(lambda: unpack_bytes(old[:HEADER]), "bad stream", "RPKZ stream missing")


# --- 2. PmapWriter packed and raw output -----------------------------------------------------------

def test_pmap_writer(tmp):
    w = PmapWriter()
    w.add("TEST", mixed("pmap", 5000), 7)
    raw_path = os.path.join(tmp, "raw.pmap")
    packed_path = os.path.join(tmp, "packed.pmap")
    w.write(raw_path, compress=False)
    w.write(packed_path, compress=True)
    with open(raw_path, "rb") as f:
        raw = f.read()
    with open(packed_path, "rb") as f:
        packed = f.read()
    check(raw[:4] == b"PMAP" and not is_packed(raw), "compress=False writes a raw PMAP")
    check(is_packed(packed) and unpack_bytes(packed) == raw, "compress=True writes a packed PMAP")
    check(is_deep_packed(packed), "PmapWriter picks RPKX for data where LZMA wins")
    check(w.raw_size == len(raw) and w.stored_size == len(packed), "writer reports both sizes")
    check(read_packed(packed_path) == raw, "PmapWriter output reads back")


# --- 3. Old-format fixture, packdata and storage report --------------------------------------------

def make_old_fixture(folder):
    """Writes a small data folder in the formats of the 1.16.0 converter. Returns the original parts."""
    os.makedirs(os.path.join(folder, "maps"), exist_ok=True)
    parts = {"whole": {}}
    for rel in ("maps/testroom.pmap", "maps/testroom.low.pmap", "ui.pak", "props.ppak",
                "props.low.ppak", "npcs.pnpc", "npcs.low.pnpc", "sounds.psnd", "vmodels.pvmd"):
        data = mixed(rel, 2200 + 137 * len(rel))
        with open(os.path.join(folder, rel), "wb") as f:
            f.write(data)
        parts["whole"][rel] = data
    with open(os.path.join(folder, "autoload.txt"), "w", newline="\n") as f:
        f.write("testroom 0 0 0 0\n")

    # Extra props: 2 models, low and high blobs, old padded raw packs.
    lows = [b"MODEL L0 " + mixed("low0", 1400), b"MODEL L1 " + mixed("low1", 1100)]
    highs = [b"MODEL H0 " + mixed("high0", 2300), b"MODEL H1 " + mixed("high1", 1700)]
    packs = {"low": bytearray(b"\0" * 32), "high": bytearray()}
    entries = []
    for i, (lb, hb) in enumerate(zip(lows, highs)):
        spots = []
        for key, blob in (("low", lb), ("high", hb)):
            buf = packs[key]
            buf += b"\0" * ((-len(buf)) % 64)
            spots.append((len(buf), len(blob)))
            buf += blob
        entries.append(packdata.PROPX_ENTRY.pack(
            f"Extra {i}".encode(), -8, -8, -8, 8, 8, 8, 10.0, 0, 0, 1,
            spots[0][0], spots[1][0], spots[0][1], spots[1][1]))
    with open(os.path.join(folder, "props_x.low.ppak"), "wb") as f:
        f.write(packs["low"])
    with open(os.path.join(folder, "props_x.ppak"), "wb") as f:
        f.write(packs["high"])
    with open(os.path.join(folder, "props_x.idx"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PXIX", 1, len(entries), 1))
        f.write(struct.pack("<24s", b"HL2 Misc"))
        f.write(b"".join(entries))
    parts["extras"] = {"low": lows, "high": highs}

    icons = [b"ICON0" + mixed("icon0", ICON_BYTES - 5), b"ICON1" + mixed("icon1", ICON_BYTES - 5)]
    with open(os.path.join(folder, "props_x.icons"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PXIC", len(icons), 0, 0) + b"".join(icons))
    parts["icons"] = icons

    thumbs = [("testroom", b"THMB0" + mixed("thumb0", THUMB_BYTES - 5)),
              ("gm_construct", b"THMB1" + mixed("thumb1", THUMB_BYTES - 5))]
    with open(os.path.join(folder, "thumbs.pak"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PTHB", len(thumbs), 0, 0))
        ofs = 16 + 36 * len(thumbs)
        table = bytearray()
        for name, blob in thumbs:
            table += struct.pack("<32sI", name.encode(), ofs)
            ofs += len(blob)
        f.write(table)
        f.write(b"".join(blob for _n, blob in thumbs))
    parts["thumbs"] = thumbs
    return parts


def test_packdata(tmp):
    data_dir = os.path.join(tmp, "data")
    raw_copy = os.path.join(tmp, "raw_copy")
    os.makedirs(raw_copy)
    parts = make_old_fixture(data_dir)
    shutil.copytree(data_dir, raw_copy, dirs_exist_ok=True)
    snap = snapshot(data_dir)

    # A dry run reports the savings and writes nothing.
    logs, log = collect_logs()
    res = packdata.compact_data(data_dir, dry_run=True, log=log)
    check(snapshot(data_dir) == snap, "dry run writes nothing")
    check(res["changed"] > 0 and res["after"] < res["before"], "dry run reports savings")
    check(any("would be compressed" in line for line in logs), "dry run wording")
    dry = res

    logs, log = collect_logs()
    res = packdata.compact_data(data_dir, dry_run=False, log=log)
    check((res["before"], res["after"], res["changed"]) == (dry["before"], dry["after"], dry["changed"]),
          "real run matches dry run")

    # Whole files are packed (RPKX or, when smaller, RPKZ) and unpack to the original bytes.
    for rel, original in parts["whole"].items():
        with open(os.path.join(data_dir, rel), "rb") as f:
            blob = f.read()
        check(is_packed(blob) and len(blob) < len(original), f"{rel} was packed")
        check(unpack_bytes(blob) == original, f"{rel} unpacks to the original")
        if rel.startswith("maps/testroom.pmap"):
            check(is_deep_packed(blob), f"{rel} uses RPKX")

    # Extra props: every blob in props_x.idx points at a packed blob with its old bytes.
    got = packdata._read_extras_index(data_dir)
    check(got is not None, "props_x.idx still reads")
    _header, entries = got
    packs = []
    for name in packdata.EXTRAS_PACKS:
        with open(os.path.join(data_dir, name), "rb") as f:
            packs.append(f.read())
    for i, e in enumerate(entries):
        for t, tier in ((0, "low"), (1, "high")):
            ofs, size = e[packdata.PROPX_ENTRY_OFF[t]], e[packdata.PROPX_ENTRY_SIZE[t]]
            blob = packs[t][ofs : ofs + size]
            check(is_packed(blob), f"extra {i} {tier} blob is packed")
            check(unpack_bytes(blob) == parts["extras"][tier][i], f"extra {i} {tier} blob data")
    raw_x, stored_x = packdata.extras_sizes(data_dir)
    orig_x = sum(len(b) for tier in ("low", "high") for b in parts["extras"][tier])
    check(raw_x == orig_x and stored_x < orig_x, "extras_sizes raw and stored totals")
    check(0 < stored_x < len(packs[0]) + len(packs[1]) + 200, "extras packs shrank")

    # Icons: PXI2 table and packed blobs.
    with open(os.path.join(data_dir, "props_x.icons"), "rb") as f:
        icons_file = f.read()
    check(icons_file[:4] == b"PXI2", "icons became PXI2")
    count = struct.unpack_from("<I", icons_file, 4)[0]
    check(count == len(parts["icons"]), "PXI2 count")
    for i, original in enumerate(parts["icons"]):
        ofs, size = struct.unpack_from("<II", icons_file, 16 + i * 8)
        check(is_packed(icons_file[ofs : ofs + size]), f"icon {i} is packed")
        check(unpack_bytes(icons_file[ofs : ofs + size]) == original, f"icon {i} data")
    raw_i, stored_i = packdata.icons_sizes(data_dir)
    check(raw_i == len(parts["icons"]) * ICON_BYTES and stored_i < raw_i, "icons_sizes")
    check(stored_i < len(icons_file), "icons file shrank")

    # Thumbnails: PTH2 table and packed blobs.
    with open(os.path.join(data_dir, "thumbs.pak"), "rb") as f:
        thumbs_file = f.read()
    check(thumbs_file[:4] == b"PTH2", "thumbnails became PTH2")
    count = struct.unpack_from("<I", thumbs_file, 4)[0]
    check(count == len(parts["thumbs"]), "PTH2 count")
    for i, (name, original) in enumerate(parts["thumbs"]):
        got_name, ofs, size = struct.unpack_from("<32sII", thumbs_file, 16 + i * 40)
        check(got_name.split(b"\0", 1)[0] == name.encode(), f"thumb {i} name")
        check(is_packed(thumbs_file[ofs : ofs + size]), f"thumb {i} is packed")
        check(unpack_bytes(thumbs_file[ofs : ofs + size]) == original, f"thumb {i} data")
    raw_t, stored_t = packdata.thumbs_sizes(data_dir)
    check(raw_t == len(parts["thumbs"]) * THUMB_BYTES and stored_t < raw_t, "thumbs_sizes")
    check(stored_t < len(thumbs_file), "thumbs file shrank")

    # Second run does nothing.
    snap_done = snapshot(data_dir)
    logs, log = collect_logs()
    res2 = packdata.compact_data(data_dir, dry_run=False, log=log)
    check(res2["changed"] == 0, "second run compresses nothing")
    check(res2["before"] == res2["after"], "second run shows no size change")
    check(snapshot(data_dir) == snap_done, "second run leaves files untouched")
    check(any("0 file(s)/blob(s) compressed" in line for line in logs), "second run wording")

    # Storage report: same uncompressed size before and after, less on the card after.
    logs_raw, log_raw = collect_logs()
    t_raw = packdata.storage_report(raw_copy, log=log_raw)
    logs_new, log_new = collect_logs()
    t_new = packdata.storage_report(data_dir, log=log_new)
    check(t_raw["stored"] == t_raw["raw"], "raw copy reports nothing saved")
    check(t_new["raw"] == t_raw["raw"], "storage report uncompressed total")
    check(t_new["stored"] < t_raw["stored"], "storage report shows space saved")
    check(t_new["files"] == t_raw["files"], "storage report file count")
    check(all(any(key in line for line in logs_new) for key in ("maps", "UI", "extra props", "prop packs")),
          "storage report lists groups")

    # Wrong folder: the game folder instead of its data folder is refused with a hint.
    game_dir = os.path.join(tmp, "game")
    os.makedirs(os.path.join(game_dir, "data"), exist_ok=True)
    with open(os.path.join(game_dir, "EBOOT.PBP"), "wb") as f:
        f.write(b"fake")
    expect_error(lambda: packdata.compact_data(game_dir), "data folder", "game folder refused")
    expect_error(lambda: packdata.storage_report(game_dir), "data folder", "game folder refused (storage)")

    # A folder with no game data (only lists or configs) is refused instead of reporting 0 B.
    empty_dir = os.path.join(tmp, "not_data")
    os.makedirs(empty_dir)
    with open(os.path.join(empty_dir, "autoload.txt"), "w") as f:
        f.write("testroom 0 0 0 0\n")
    expect_error(lambda: packdata.compact_data(empty_dir), "no game data", "data folder without game files refused")
    expect_error(lambda: packdata.storage_report(empty_dir), "no game data", "storage refuses folder without game data")
    expect_error(lambda: fitdata.fit_data(empty_dir, os.path.join(tmp, "fit_empty"), 1024 * 1024,
                                          log=lambda _m: None), "no game data", "fitdata refuses folder without game data")

    # Incompressible whole file stays raw and counts as 0% saved; build metadata is not counted.
    noise_dir = os.path.join(tmp, "noise")
    os.makedirs(noise_dir)
    noise = random_bytes(2048)
    with open(os.path.join(noise_dir, "props.ppak"), "wb") as f:
        f.write(noise)
    for meta in (".bspconv-cache.json", "props.ppak.manifest.json"):
        with open(os.path.join(noise_dir, meta), "w", newline="\n") as f:
            f.write('{"note": "' + "x" * 3000 + '"}\n')
    meta_report = packdata.storage_report(noise_dir, log=lambda _m: None)
    check(meta_report["files"] == 1 and meta_report["stored"] == len(noise),
          "storage report ignores build manifests and cache")
    res = packdata.compact_data(noise_dir, log=lambda _m: None)
    check(res["changed"] == 0 and res["before"] == res["after"], "incompressible whole file untouched")
    with open(os.path.join(noise_dir, "props.ppak"), "rb") as f:
        check(f.read() == noise, "incompressible bytes unchanged")


def test_packdata_upgrade(tmp):
    """1.17.0 RPKZ data becomes RPKX in place, and a second run leaves it alone."""
    folder = os.path.join(tmp, "upgrade")
    os.makedirs(folder)
    raw = mixed("upgrade", 40000) + bytes(range(256)) * 30
    old = pack_zlib(raw)
    deep = pack_lzma(raw)
    check(len(deep) < len(old), "test data is smaller with RPKX than RPKZ")
    with open(os.path.join(folder, "props.ppak"), "wb") as f:
        f.write(old)
    res = packdata.compact_data(folder, log=lambda _m: None)
    check(res["changed"] == 1 and res["after"] < res["before"], "packdata shrank the RPKZ file")
    with open(os.path.join(folder, "props.ppak"), "rb") as f:
        blob = f.read()
    check(is_deep_packed(blob) and unpack_bytes(blob) == raw, "file upgraded to RPKX")
    check(packdata.storage_report(folder, log=lambda _m: None)["raw"] == len(raw), "upgraded file reports raw size")
    snap = snapshot(folder)
    res2 = packdata.compact_data(folder, log=lambda _m: None)
    check(res2["changed"] == 0 and snapshot(folder) == snap, "upgraded data is stable")


# --- 4. Budget fitter ------------------------------------------------------------------------------

def make_fit_fixture(folder):
    os.makedirs(os.path.join(folder, "maps"))
    top = ["ui.pak", "props.ppak", "props.low.ppak", "npcs.pnpc", "npcs.low.pnpc",
           "sounds.psnd", "sounds.low.psnd", "vmodels.pvmd", "vmodels.low.pvmd"]
    for name in top:
        with open(os.path.join(folder, name), "wb") as f:
            f.write(mixed("top " + name, 3200 + 190 * len(name)))
    # Valid extras index/packs and icons, so fitdata can compact the PXIX and PXI2 layouts.
    lows = [mixed("fitlow0", 1300), mixed("fitlow1", 1500)]
    highs = [mixed("fithigh0", 1900), mixed("fithigh1", 2100)]
    packs = {"low": bytearray(b"\0" * 64), "high": bytearray()}
    entries = []
    for i, (lb, hb) in enumerate(zip(lows, highs)):
        spots = []
        for key, blob in (("low", lb), ("high", hb)):
            buf = packs[key]
            buf += b"\0" * ((-len(buf)) % 64)
            spots.append((len(buf), len(blob)))
            buf += blob
        entries.append(packdata.PROPX_ENTRY.pack(
            f"Fit Extra {i}".encode(), -8, -8, -8, 8, 8, 8, 10.0, 0, 0, 1,
            spots[0][0], spots[1][0], spots[0][1], spots[1][1]))
    with open(os.path.join(folder, "props_x.low.ppak"), "wb") as f:
        f.write(packs["low"])
    with open(os.path.join(folder, "props_x.ppak"), "wb") as f:
        f.write(packs["high"])
    with open(os.path.join(folder, "props_x.idx"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PXIX", 1, len(entries), 1) + struct.pack("<24s", b"HL2 Misc")
                + b"".join(entries))
    icons = [mixed("fiticon0", ICON_BYTES), mixed("fiticon1", ICON_BYTES)]
    with open(os.path.join(folder, "props_x.icons"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PXIC", len(icons), 0, 0) + b"".join(icons))
    thumbs = [("gm_construct", mixed("fitthumb", THUMB_BYTES))]
    with open(os.path.join(folder, "thumbs.pak"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PTHB", len(thumbs), 0, 0))
        ofs = 16 + 36 * len(thumbs)
        table = bytearray()
        for name, blob in thumbs:
            table += struct.pack("<32sI", name.encode(), ofs)
            ofs += len(blob)
        f.write(table + b"".join(blob for _n, blob in thumbs))
    with open(os.path.join(folder, "npcs.ps2.pnpc"), "wb") as f:
        f.write(mixed("npcs.ps2.pnpc", 2500))
    map_files = [
        "gm_construct.pmap", "gm_construct.low.pmap", "gm_construct.ppak", "gm_construct.low.ppak",
        "gm_construct.pnav", "gm_flatgrass.low.pmap", "gm_bigcity.pmap",
        "de_dust2.pmap", "de_dust2.low.pmap", "cs_office.low.pmap",
    ]
    for name in map_files:
        with open(os.path.join(folder, "maps", name), "wb") as f:
            f.write(mixed("map " + name, 3600 + 230 * len(name)))
    os.makedirs(os.path.join(folder, "lua", "gamemodes"), exist_ok=True)
    with open(os.path.join(folder, "lua", "gamemodes", "test.lua"), "w", newline="\n") as f:
        f.write("-- support file\n")
    with open(os.path.join(folder, "autoload.txt"), "w", newline="\n") as f:
        f.write("gm_construct 0 0 0 0\n")
    with open(os.path.join(folder, "maps", "workshop.txt"), "w", newline="\n") as f:
        f.write("gm_construct\n")
    for rel in ("props.low.ppak.manifest.json", ".bspconv-cache.json",
                "maps/gm_construct.low.pmap.manifest.json", "maps/.bspconv-cache.json"):
        with open(os.path.join(folder, *rel.split("/")), "w", newline="\n") as f:
            f.write('{"note": "' + "x" * 2500 + '"}\n')
    os.makedirs(os.path.join(folder, "saves"), exist_ok=True)
    with open(os.path.join(folder, "saves", "old.sav"), "wb") as f:
        f.write(b"not part of the fitted folder")
    return {"lows": lows, "icons": icons}


def _bundle_size(out_dir, base):
    total = 0
    for name in os.listdir(os.path.join(out_dir, "maps")):
        if name == base or name.startswith(base + "."):
            total += os.path.getsize(os.path.join(out_dir, "maps", name))
    return total


def test_fitdata(tmp):
    src = os.path.join(tmp, "fit_src")
    parts = make_fit_fixture(src)
    snap_src = snapshot(src)

    # A large budget keeps every map, but only the low-detail files.
    out_all = os.path.join(tmp, "fit_all")
    logs, log = collect_logs()
    res = fitdata.fit_data(src, out_all, 10 * 1024 * 1024, log=log, with_extras=False)
    check(snapshot(src) == snap_src, "fitdata does not touch the source folder")
    check(res["maps"][:3] == ["gm_construct", "gm_flatgrass", "gm_bigcity"], "GMod maps come first")
    check(set(res["maps"]) == {"gm_construct", "gm_flatgrass", "gm_bigcity", "de_dust2", "cs_office"},
          "all maps fitted with a large budget")
    check(res["skipped_maps"] == [], "no maps skipped with a large budget")
    out_files = snapshot(out_all)
    for gone in ("props.ppak", "npcs.pnpc", "sounds.psnd", "vmodels.pvmd", "npcs.ps2.pnpc",
                 "props_x.low.ppak", "props_x.idx", "props_x.icons",
                 "maps/gm_construct.pmap", "maps/gm_construct.ppak", "maps/de_dust2.pmap",
                 "saves/old.sav", "props.low.ppak.manifest.json", ".bspconv-cache.json",
                 "maps/gm_construct.low.pmap.manifest.json", "maps/.bspconv-cache.json"):
        check(gone not in out_files, f"fitdata leaves out {gone}")
    support_rels = ("lua/gamemodes/test.lua", "autoload.txt", "maps/workshop.txt")
    check(res["support_bytes"] == sum(len(snap_src[r]) for r in support_rels),
          "fitdata support size ignores build metadata")
    for kept in ("ui.pak", "props.low.ppak", "npcs.low.pnpc", "sounds.low.psnd", "vmodels.low.pvmd",
                 "lua/gamemodes/test.lua", "autoload.txt", "maps/workshop.txt", "maps/gm_construct.low.pmap",
                 "maps/gm_construct.low.ppak", "maps/gm_construct.pnav", "maps/gm_flatgrass.low.pmap",
                 "maps/gm_bigcity.pmap"):
        check(kept in out_files, f"fitdata keeps {kept}")
    check(all(is_packed(blob) for rel, blob in out_files.items()
              if rel != "thumbs.pak" and rel.endswith((".pak", ".pmap", ".ppak", ".pnav", ".pnpc", ".psnd", ".pvmd"))),
          "selected data files are packed")
    check(out_files["thumbs.pak"][:4] == b"PTH2", "thumbs.pak stays a raw PTH2 table")
    raw_t, stored_t = packdata.thumbs_sizes(out_all)
    check(raw_t == THUMB_BYTES and stored_t < len(out_files["thumbs.pak"]), "thumbnail blob is packed inside PTH2")
    with open(os.path.join(src, "maps", "gm_construct.low.pmap"), "rb") as f:
        original = f.read()
    check(unpack_bytes(out_files["maps/gm_construct.low.pmap"]) == original, "fitted map unpacks to source")
    check(sum(len(b) for b in out_files.values()) == res["total"], "fitdata total matches the folder")
    check(any("5 maps" in line or "5  maps" in line for line in logs), "fitdata summary line")

    # Extra props are optional and use the low pack, index and icons together.
    out_extras = os.path.join(tmp, "fit_extras")
    res_ex = fitdata.fit_data(src, out_extras, 10 * 1024 * 1024, log=lambda _m: None, with_extras=True)
    ex_files = snapshot(out_extras)
    for kept in ("props_x.low.ppak", "props_x.idx", "props_x.icons"):
        check(kept in ex_files, f"with_extras keeps {kept}")
    check("props_x.ppak" not in ex_files, "with_extras leaves out the full extras pack")
    check(ex_files["props_x.idx"][:4] == b"PXIX", "extras index stays raw PXIX")
    check(ex_files["props_x.icons"][:4] == b"PXI2", "icons stay a raw PXI2 table")
    got = packdata._read_extras_index(out_extras)
    check(got is not None, "fitted extras index parses")
    _hdr, out_entries = got
    for i, e in enumerate(out_entries):
        check(e[packdata.PROPX_ENTRY_SIZE[1]] == 0 and e[packdata.PROPX_ENTRY_OFF[1]] == 0,
              "full-detail extras offsets are cleared")
        ofs, size = e[packdata.PROPX_ENTRY_OFF[0]], e[packdata.PROPX_ENTRY_SIZE[0]]
        blob = ex_files["props_x.low.ppak"][ofs : ofs + size]
        check(is_packed(blob) and unpack_bytes(blob) == parts["lows"][i], f"fitted extra {i} blob")
    raw_i, stored_i = packdata.icons_sizes(out_extras)
    check(raw_i == len(parts["icons"]) * ICON_BYTES and stored_i < len(ex_files["props_x.icons"]),
          "icons are packed inside PXI2")
    raw_x, stored_x = packdata.extras_sizes(out_extras)
    check(raw_x == sum(len(b) for b in parts["lows"]) and 0 < stored_x < raw_x
          and stored_x <= len(ex_files["props_x.low.ppak"]), "extras sizes after fitting")
    check(res_ex["extras_bytes"] > 0, "fitdata reports extras bytes")

    # A tight budget keeps the core, support files and only gm_construct.
    core_total = res["core_bytes"] + res["support_bytes"]
    gm_size = _bundle_size(out_all, "gm_construct")
    out_tight = os.path.join(tmp, "fit_tight")
    res_t = fitdata.fit_data(src, out_tight, core_total + gm_size, log=lambda _m: None)
    check(res_t["maps"] == ["gm_construct"], "tight budget keeps only gm_construct")
    check(set(res_t["skipped_maps"]) == {"gm_flatgrass", "gm_bigcity", "de_dust2", "cs_office"},
          "tight budget skips the other maps")
    check(res_t["total"] <= core_total + gm_size, "tight fitted folder is within the budget")
    check(res_t["total"] == sum(os.path.getsize(os.path.join(r, n)) for r, _d, fs in os.walk(out_tight) for n in fs),
          "tight fitted folder size matches the report")

    # Errors: non-empty output, output inside the data folder, too small a budget, game folder used as data.
    expect_error(lambda: fitdata.fit_data(src, out_all, 1024 * 1024, log=lambda _m: None),
                 "not empty", "non-empty output refused")
    expect_error(lambda: fitdata.fit_data(src, os.path.join(src, "fitted"), 1024 * 1024, log=lambda _m: None),
                 "outside the source", "output inside data refused")
    expect_error(lambda: fitdata.fit_data(src, os.path.join(tmp, "fit_tiny"), 100, log=lambda _m: None),
                 "core packs", "tiny budget refused")
    game_dir = os.path.join(tmp, "fit_game")
    os.makedirs(os.path.join(game_dir, "data"), exist_ok=True)
    with open(os.path.join(game_dir, "EBOOT.PBP"), "wb") as f:
        f.write(b"fake")
    expect_error(lambda: fitdata.fit_data(game_dir, os.path.join(tmp, "fit_bad"), 1024 * 1024,
                                          log=lambda _m: None), "data folder", "game folder refused")


# --- 5. Engine decoders (psp/src/pakz.c + LZMA) on the PC, when a compiler is available -------------

def build_pakz(tmp):
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        return None, "no C compiler"
    pspdev = os.environ.get("PSPDEV") or os.path.expanduser("~/pspdev")
    incs = [os.path.join(pspdev, "psp", "include"), os.path.join(pspdev, "psp", "sdk", "include"), "/usr/include"]
    inc = next((d for d in incs if os.path.isfile(os.path.join(d, "zlib.h"))), None)
    if not inc:
        return None, "zlib.h not found"
    out = os.path.join(tmp, "libpakz.so")
    src = os.path.join(ROOT, "psp", "src")
    base = [cc, "-shared", "-fPIC", "-O2", f"-I{src}", f"-I{os.path.join(src, 'lzma')}", f"-I{inc}",
            os.path.join(src, "pakz.c"), os.path.join(src, "lzma", "LzmaDec.c"), "-o", out]
    attempts = []
    if os.path.isdir("/usr/lib/x86_64-linux-gnu"):
        attempts.append(["-L/usr/lib/x86_64-linux-gnu", "-Wl,-l:libz.so.1"])
    attempts.append(["-lz"])
    for extra in attempts:
        p = subprocess.run(base + extra, capture_output=True, text=True)
        if p.returncode == 0 and os.path.isfile(out):
            return out, None
    return None, "could not link zlib"


def test_engine_decoder(tmp):
    lib_path, why = build_pakz(tmp)
    if not lib_path:
        print(f"  engine decoder: skipped ({why})")
        return False
    lib = ctypes.CDLL(lib_path)
    lib.pakz_unpack.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    lib.pakz_unpack.restype = ctypes.c_int
    lib.pakz_unpack_stream.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    lib.pakz_unpack_stream.restype = ctypes.c_int
    lib.pakz_parse_header.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    lib.pakz_parse_header.restype = ctypes.c_int

    raw = mixed("engine", 60000) + bytes(range(256)) * 30
    deep = pack_lzma(raw)
    old = pack_zlib(raw)
    check(is_deep_packed(deep) and len(deep) < len(old), "engine test payload is RPKX")

    n = ctypes.c_uint(0)
    hdr = ctypes.create_string_buffer(deep[:XHEADER], XHEADER)
    check(lib.pakz_parse_header(hdr, ctypes.byref(n)) == 2 and n.value == len(raw), "parse RPKX header")
    old_hdr = ctypes.create_string_buffer(old[:HEADER], XHEADER)
    check(lib.pakz_parse_header(old_hdr, ctypes.byref(n)) == 1 and n.value == len(raw), "parse RPKZ header")
    bad_hdr = bytearray(deep[:XHEADER])
    bad_hdr[12] = 1
    check(lib.pakz_parse_header(ctypes.create_string_buffer(bytes(bad_hdr), XHEADER), ctypes.byref(n)) == -1,
          "parse_header rejects RPKX flags")
    bad_hdr = bytearray(deep[:XHEADER])
    bad_hdr[22] = 1
    check(lib.pakz_parse_header(ctypes.create_string_buffer(bytes(bad_hdr), XHEADER), ctypes.byref(n)) == -1,
          "parse_header rejects RPKX reserved bytes")

    def unpack(src, dst_size):
        dst = ctypes.create_string_buffer(dst_size)
        rc = lib.pakz_unpack(ctypes.create_string_buffer(src, len(src)), len(src), dst, dst_size)
        return rc, dst.raw

    cb_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)

    def stream_unpack(src, dst_size, step=7):
        state = {"pos": 0}

        def read_cb(_ctx, buf, want):
            pos = state["pos"]
            take = min(int(want), step, len(src) - pos)
            if take <= 0:
                return 0
            ctypes.memmove(buf, src[pos : pos + take], take)
            state["pos"] = pos + take
            return take

        cb = cb_type(read_cb)
        dst = ctypes.create_string_buffer(dst_size)
        rc = lib.pakz_unpack_stream(ctypes.cast(cb, ctypes.c_void_p), None, dst, dst_size)
        return rc, dst.raw

    for label, blob in (("RPKX", deep), ("RPKZ", old)):
        rc, out = unpack(blob, len(raw))
        check(rc == 0 and out == raw, f"pakz_unpack decodes Python's {label}")
        rc, _ = unpack(blob, len(raw) - 1)
        check(rc == -1, f"pakz_unpack rejects a wrong buffer size ({label})")
        rc, _ = unpack(blob[:-8], len(raw))
        check(rc == -1, f"pakz_unpack rejects a cut stream ({label})")
        bad = bytearray(blob)
        bad[-3] ^= 0xFF
        rc, _ = unpack(bytes(bad), len(raw))
        check(rc == -1, f"pakz_unpack rejects a damaged stream or CRC ({label})")
        bad = bytearray(blob)
        bad[8] ^= 0x01
        rc, _ = unpack(bytes(bad), len(raw))
        check(rc == -1, f"pakz_unpack rejects a wrong CRC-32 ({label})")
        rc, out = stream_unpack(blob, len(raw))
        check(rc == 0 and out == raw, f"pakz_unpack_stream decodes Python's {label} (short reads)")
        rc, _ = stream_unpack(blob, len(raw) - 1)
        check(rc == -1, f"pakz_unpack_stream rejects a wrong buffer size ({label})")
        rc, _ = stream_unpack(blob[:-8], len(raw))
        check(rc == -1, f"pakz_unpack_stream rejects a cut stream ({label})")
        bad = bytearray(blob)
        bad[8] ^= 0x01
        rc, _ = stream_unpack(bytes(bad), len(raw))
        check(rc == -1, f"pakz_unpack_stream rejects a wrong CRC-32 ({label})")

    print("  engine decoder: pakz.c and LzmaDec.c compiled and decoded RPKX and RPKZ payloads")
    return True


def main():
    failures = 0
    with tempfile.TemporaryDirectory(prefix="retcons-storage-test-") as tmp:
        tests = [
            ("RPKX/RPKZ packers", lambda: test_pakpack(tmp)),
            ("PmapWriter", lambda: test_pmap_writer(tmp)),
            ("in-place compaction and storage report", lambda: test_packdata(tmp)),
            ("RPKZ to RPKX upgrade", lambda: test_packdata_upgrade(tmp)),
            ("128 MB budget fitter", lambda: test_fitdata(tmp)),
            ("engine decoders", lambda: test_engine_decoder(tmp)),
        ]
        for name, fn in tests:
            try:
                fn()
                print(f"PASS  {name}")
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"FAIL  {name}: {e}")
    if failures:
        print(f"{failures} test(s) failed")
        return 1
    print("All storage tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
