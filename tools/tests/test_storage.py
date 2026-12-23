#!/usr/bin/env python3
"""Self-test for the storage formats. Needs no Valve game data.

Run from the retcons-mod folder:
    python3 tools/tests/test_storage.py

It checks the RPKZ packer, PmapWriter's packed output, in-place compaction of old-format data
(`packdata`) and the `storage` report. When a C compiler, zlib and zlib.h are found it also
compiles psp/src/pakz.c for the PC and checks the engine's decoder against the Python packer.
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

from bspconv import packdata  # noqa: E402
from bspconv.pakpack import (HEADER, MAGIC, is_packed, pack_bytes, packed_header, raw_size,  # noqa: E402
                             raw_size_of, read_packed, unpack_bytes)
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


# --- 1. RPKZ packer ---------------------------------------------------------------------------------

def test_pakpack(tmp):
    raw = pattern("payload", 6000) + bytes(range(256)) * 8
    blob = pack_bytes(raw)
    check(is_packed(blob), "compressible data was packed")
    check(len(blob) < len(raw), "packed blob is smaller")
    magic, raw_size_hdr, crc_hdr, flags = struct.unpack_from("<4sIII", blob, 0)
    check(magic == MAGIC and raw_size_hdr == len(raw) and flags == 0, "header fields")
    check(crc_hdr == zlib.crc32(raw) & 0xFFFFFFFF, "header CRC-32")
    check(unpack_bytes(blob) == raw, "unpack_bytes round trip")
    check(raw_size_of(blob) == len(raw), "raw_size_of packed")
    check(pack_bytes(blob) == blob, "packing a packed blob leaves it alone")

    path = os.path.join(tmp, "a.pmap")
    with open(path, "wb") as f:
        f.write(blob)
    check(read_packed(path) == raw, "read_packed round trip")
    check(packed_header(path) == (len(raw), len(blob)), "packed_header")
    check(raw_size(path) == len(raw), "raw_size")

    # Incompressible data stays raw.
    noise = random_bytes(1024)
    check(not is_packed(noise) and pack_bytes(noise) == noise, "incompressible data stays raw")
    check(unpack_bytes(noise) == noise and raw_size_of(noise) == len(noise), "raw pass-through")

    # Damage checks.
    bad_crc = bytearray(blob)
    bad_crc[8] ^= 0x55
    expect_error(lambda: unpack_bytes(bytes(bad_crc)), "CRC-32", "CRC mismatch")
    bad_flags = bytearray(blob)
    bad_flags[12] = 1
    expect_error(lambda: unpack_bytes(bytes(bad_flags)), "flags", "flags check")
    expect_error(lambda: unpack_bytes(blob[:-5]), "bad stream", "cut stream")
    expect_error(lambda: unpack_bytes(blob[:HEADER]), "bad stream", "stream missing")
    bad_body = bytearray(blob)
    bad_body[-12] ^= 0x55
    expect_error(lambda: unpack_bytes(bytes(bad_body)), "", "damaged payload")
    check(unpack_bytes(noise[:HEADER - 1]) == noise[:HEADER - 1], "short non-RPKZ blob passes through")


# --- 2. PmapWriter packed and raw output -------------------------------------------------------------

def test_pmap_writer(tmp):
    w = PmapWriter()
    w.add("TEST", pattern("pmap", 3000), 7)
    raw_path = os.path.join(tmp, "raw.pmap")
    packed_path = os.path.join(tmp, "packed.pmap")
    w.write(raw_path, compress=False)
    w.write(packed_path, compress=True)
    with open(raw_path, "rb") as f:
        raw = f.read()
    with open(packed_path, "rb") as f:
        packed = f.read()
    check(raw[:4] == b"PMAP" and not is_packed(raw), "compress=False writes a raw PMAP")
    check(is_packed(packed) and unpack_bytes(packed) == raw, "compress=True writes RPKZ around the PMAP")
    check(w.raw_size == len(raw) and w.stored_size == len(packed), "writer reports both sizes")
    check(read_packed(packed_path) == raw, "PmapWriter output reads back")


# --- 3. Old-format fixture and packdata --------------------------------------------------------------

def make_old_fixture(folder):
    """Writes a small data folder in the formats of the 1.16.0 converter. Returns the original parts."""
    os.makedirs(os.path.join(folder, "maps"), exist_ok=True)
    parts = {"whole": {}}
    for rel in ("maps/testroom.pmap", "maps/testroom.low.pmap", "ui.pak", "props.ppak",
                "props.low.ppak", "npcs.pnpc", "npcs.low.pnpc", "sounds.psnd", "vmodels.pvmd"):
        data = pattern(rel, 1500 + 137 * len(rel))
        with open(os.path.join(folder, rel), "wb") as f:
            f.write(data)
        parts["whole"][rel] = data
    with open(os.path.join(folder, "autoload.txt"), "w", newline="\n") as f:
        f.write("testroom 0 0 0 0\n")

    # Extra props: 2 models, low and high blobs, old padded raw packs.
    lows = [b"MODEL L0 " + pattern("low0", 900), b"MODEL L1 " + pattern("low1", 700)]
    highs = [b"MODEL H0 " + pattern("high0", 1500), b"MODEL H1 " + pattern("high1", 1100)]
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

    icons = [b"ICON0" + pattern("icon0", ICON_BYTES - 5), b"ICON1" + pattern("icon1", ICON_BYTES - 5)]
    with open(os.path.join(folder, "props_x.icons"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PXIC", len(icons), 0, 0) + b"".join(icons))
    parts["icons"] = icons

    thumbs = [("testroom", b"THMB0" + pattern("thumb0", THUMB_BYTES - 5)),
              ("gm_construct", b"THMB1" + pattern("thumb1", THUMB_BYTES - 5))]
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

    # Whole files are RPKZ and unpack to the original bytes.
    for rel, original in parts["whole"].items():
        with open(os.path.join(data_dir, rel), "rb") as f:
            blob = f.read()
        check(is_packed(blob) and len(blob) < len(original), f"{rel} was packed")
        check(unpack_bytes(blob) == original, f"{rel} unpacks to the original")

    # Extra props: every blob in props_x.idx points at a valid RPKZ (or raw) blob with its old bytes.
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

    # Incompressible whole file stays raw and counts as 0% saved.
    noise_dir = os.path.join(tmp, "noise")
    os.makedirs(noise_dir)
    noise = random_bytes(2048)
    with open(os.path.join(noise_dir, "props.ppak"), "wb") as f:
        f.write(noise)
    res = packdata.compact_data(noise_dir, log=lambda _m: None)
    check(res["changed"] == 0 and res["before"] == res["after"], "incompressible whole file untouched")
    with open(os.path.join(noise_dir, "props.ppak"), "rb") as f:
        check(f.read() == noise, "incompressible bytes unchanged")


# --- 4. Engine decoder (psp/src/pakz.c) on the PC, when a compiler is available ----------------------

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
    base = [cc, "-shared", "-fPIC", "-O2", f"-I{os.path.join(ROOT, 'psp', 'src')}", f"-I{inc}",
            os.path.join(ROOT, "psp", "src", "pakz.c"), "-o", out]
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

    raw = pattern("engine", 20000) + bytes(range(256)) * 20
    blob = pack_bytes(raw)
    check(is_packed(blob), "test payload is packed")

    hdr = ctypes.create_string_buffer(blob[:HEADER], HEADER)
    n = ctypes.c_uint(0)
    check(lib.pakz_parse_header(hdr, ctypes.byref(n)) == 1 and n.value == len(raw), "pakz_parse_header")
    bad_hdr = bytearray(blob[:HEADER])
    bad_hdr[12] = 1
    check(lib.pakz_parse_header(ctypes.create_string_buffer(bytes(bad_hdr), HEADER), ctypes.byref(n)) == -1,
          "pakz_parse_header rejects flags")

    def unpack(src, dst_size):
        dst = ctypes.create_string_buffer(dst_size)
        rc = lib.pakz_unpack(ctypes.create_string_buffer(src, len(src)), len(src), dst, dst_size)
        return rc, dst.raw

    rc, out = unpack(blob, len(raw))
    check(rc == 0 and out == raw, "pakz_unpack decodes Python's RPKZ")
    rc, _ = unpack(blob, len(raw) - 1)
    check(rc == -1, "pakz_unpack rejects a wrong buffer size")
    rc, _ = unpack(blob[:-8], len(raw))
    check(rc == -1, "pakz_unpack rejects a cut stream")
    bad = bytearray(blob)
    bad[-3] ^= 0xFF
    rc, _ = unpack(bytes(bad), len(raw))
    check(rc == -1, "pakz_unpack rejects a damaged stream or CRC")
    bad = bytearray(blob)
    bad[8] ^= 0x01
    rc, _ = unpack(bytes(bad), len(raw))
    check(rc == -1, "pakz_unpack rejects a wrong CRC-32")

    # Streaming decoder with a 7-byte-at-a-time reader to exercise short reads.
    cb_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
    state = {"pos": 0}

    def read_cb(_ctx, buf, want):
        pos = state["pos"]
        take = min(int(want), 7, len(blob) - pos)
        if take <= 0:
            return 0
        ctypes.memmove(buf, blob[pos : pos + take], take)
        state["pos"] = pos + take
        return take

    cb = cb_type(read_cb)
    dst = ctypes.create_string_buffer(len(raw))
    rc = lib.pakz_unpack_stream(ctypes.cast(cb, ctypes.c_void_p), None, dst, len(raw))
    check(rc == 0 and dst.raw == raw, "pakz_unpack_stream decodes Python's RPKZ")
    state["pos"] = 0
    dst2 = ctypes.create_string_buffer(len(raw))
    check(lib.pakz_unpack_stream(ctypes.cast(cb, ctypes.c_void_p), None, dst2, len(raw) - 1) == -1,
          "pakz_unpack_stream rejects a wrong buffer size")
    print("  engine decoder: pakz.c compiled and decoded the test payloads")
    return True


def main():
    failures = 0
    with tempfile.TemporaryDirectory(prefix="retcons-storage-test-") as tmp:
        tests = [
            ("RPKZ packer", lambda: test_pakpack(tmp)),
            ("PmapWriter", lambda: test_pmap_writer(tmp)),
            ("in-place compaction and storage report", lambda: test_packdata(tmp)),
            ("engine decoder", lambda: test_engine_decoder(tmp)),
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
