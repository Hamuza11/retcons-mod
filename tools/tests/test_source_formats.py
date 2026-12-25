#!/usr/bin/env python3
"""Strict reader tests for VPK, BSP headers/lumps and WAV audio.

Run from the retcons-mod folder:
    python3 tools/tests/test_source_formats.py
"""

import os
import struct
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from bspconv import sounds, vpk  # noqa: E402
from bspconv.source import audio, bsp as source_bsp, vpk as source_vpk  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def expect_error(fn, cls, label, text=None):
    try:
        fn()
    except cls as exc:
        if text is not None:
            check(text.lower() in str(exc).lower(), f"{label}: unexpected message: {exc}")
        return exc
    raise AssertionError(f"{label}: expected {cls.__name__}")


def build_vpk(version=1, extra_entry_offset=0, truncate_tree=0, bad_term=0, preload=b"PRE",
              data=b"hello world", file_data_size=None, omit_data=False):
    tree = bytearray()
    tree += b"txt\0"
    tree += b"materials\0"
    tree += b"a\0"
    entry = struct.pack("<IHHIIH", 0x12345678, len(preload), source_vpk.DIR_ARCHIVE,
                        extra_entry_offset, len(data), 0xFFFF if not bad_term else bad_term)
    tree += entry + preload
    tree += b"\0"  # end file names
    tree += b"\0"  # end folders
    tree += b"\0"  # end extensions
    if truncate_tree:
        tree = tree[:-truncate_tree]
    header_size = 12 if version == 1 else 28
    if version == 1:
        header = struct.pack("<III", source_vpk.VPK_SIGNATURE, version, len(tree))
    else:
        fds = len(data) if file_data_size is None else file_data_size
        # v2 header: signature, version, tree size, file data size, archive MD5 size,
        # other MD5 size, signature size (28 bytes).
        header = struct.pack("<IIIIIII", source_vpk.VPK_SIGNATURE, version, len(tree), fds, 0, 0, 0)
    body = b"" if omit_data else data
    return header + bytes(tree) + body


def test_vpk_reader():
    tmp = tempfile.mkdtemp(prefix="vpk_")
    path = os.path.join(tmp, "test_dir.vpk")
    with open(path, "wb") as f:
        f.write(build_vpk(1))
    archive = vpk.Vpk(path)
    check("materials/a.txt" in archive and "MATERIALS\\A.TXT" in archive, "VPK path lookup")
    check(archive.read("materials/a.txt") == b"PRE" + b"hello world", "inline preload + data read")
    check(archive.read("missing.txt") is None, "missing VPK entry is None")
    check(archive.version == 1 and archive.data_start == len(build_vpk(1)) - len(b"hello world"),
          "VPK data start")

    # v2 header fields are checked and the data can still be inline.
    v2 = os.path.join(tmp, "test2_dir.vpk")
    with open(v2, "wb") as f:
        f.write(build_vpk(2))
    check(vpk.Vpk(v2).read("materials/a.txt") == b"PREhello world", "VPK v2 reads inline data")

    # Preload-only entries (length 0) do not need archive data.
    p_only = os.path.join(tmp, "pre_dir.vpk")
    with open(p_only, "wb") as f:
        f.write(build_vpk(1, data=b"", preload=b"ONLY"))
    check(vpk.Vpk(p_only).read("materials/a.txt") == b"ONLY", "VPK preload-only entry")

    # External numbered archive: strict bounds and missing-file errors.
    ext = os.path.join(tmp, "ext_dir.vpk")
    tree = b"txt\0\0a\0" + struct.pack("<IHHIIH", 0, 0, 0, 0, 4, 0xFFFF) + b"\0\0\0"
    header = struct.pack("<III", source_vpk.VPK_SIGNATURE, 1, len(tree))
    with open(ext, "wb") as f:
        f.write(header + tree)
    # The entry above is malformed (no folder terminator); build a proper external one.
    tree = b"txt\0materials\0a\0" + struct.pack("<IHHIIH", 0, 0, 0, 0, 4, 0xFFFF) + b"\0\0\0"
    header = struct.pack("<III", source_vpk.VPK_SIGNATURE, 1, len(tree))
    with open(ext, "wb") as f:
        f.write(header + tree)
    e = vpk.Vpk(ext)
    expect_error(lambda: e.read("materials/a.txt"), source_vpk.VpkError, "missing numbered archive",
                 "missing")
    with open(os.path.join(tmp, "ext_000.vpk"), "wb") as f:
        f.write(b"abcd")
    check(e.read("materials/a.txt") == b"abcd", "numbered archive read")
    with open(os.path.join(tmp, "ext_000.vpk"), "wb") as f:
        f.write(b"ab")
    expect_error(lambda: e.read("materials/a.txt"), source_vpk.VpkError, "short numbered archive",
                 "outside archive")

    # Damaged directory files raise VpkError.
    bad = os.path.join(tmp, "bad_dir.vpk")
    for label, blob, msg in (
        ("short header", b"VPK", "truncated"),
        ("bad signature", b"XXXX" + build_vpk(1)[4:], "not a VPK"),
        ("bad version", build_vpk(1)[:4] + struct.pack("<I", 3) + build_vpk(1)[8:], "unsupported"),
        ("truncated tree", build_vpk(1, truncate_tree=5), "truncated"),
        ("bad terminator", build_vpk(1, bad_term=0x1111), "terminator"),
        ("entry outside file", build_vpk(1, extra_entry_offset=100), "outside"),
        ("v2 data outside", build_vpk(2, file_data_size=999), "truncated"),
        ("v2 short header", build_vpk(2)[:20], "truncated"),
    ):
        with open(bad, "wb") as f:
            f.write(blob)
        expect_error(lambda bad=bad: vpk.Vpk(bad), source_vpk.VpkError, label, msg)
    expect_error(lambda: source_vpk.read_vpk(os.path.join(tmp, "nope_dir.vpk")),
                 OSError, "missing VPK open")
    check(source_vpk.read_vpk(path).read("materials/a.txt").startswith(b"PRE"), "read_vpk helper")


def test_bsp_header_reader():
    header = bytearray(8 + 64 * 16 + 4)
    struct.pack_into("<4si", header, 0, b"VBSP", 20)
    # A lump at the end of the file with inline data.
    data = b"lump-data"
    header += data
    struct.pack_into("<iii4s", header, 8 + 8 * 16, len(header) - len(data), len(data), 0, b"\0\0\0\0")
    struct.pack_into("<i", header, 8 + 64 * 16, 7)
    raw = bytes(header)
    parsed = source_bsp.read_source_header(raw, "good.bsp")
    check(parsed.version == 20 and parsed.revision == 7, "Source header version/revision")
    check(parsed.lump(8) == data and parsed.lumps[8][0] == len(raw) - len(data), "lump access")
    expect_error(lambda: source_bsp.read_source_header(raw[:100], "short.bsp"), source_bsp.BspHeaderError,
                 "short header", "truncated")
    expect_error(lambda: source_bsp.read_source_header(b"XXXX" + raw[4:], "bad.bsp"), source_bsp.BspHeaderError,
                 "bad ident", "not a Source BSP")
    bad = bytearray(raw)
    struct.pack_into("<i", bad, 4, 18)
    expect_error(lambda: source_bsp.read_source_header(bytes(bad), "old.bsp"), source_bsp.BspHeaderError,
                 "old version", "unsupported")
    bad = bytearray(raw)
    struct.pack_into("<i", bad, 8 + 3 * 16, 99999)
    expect_error(lambda: source_bsp.read_source_header(bytes(bad), "oob.bsp"), source_bsp.BspHeaderError,
                 "lump offset outside", "outside")
    bad = bytearray(raw)
    struct.pack_into("<i", bad, 8 + 3 * 16 + 4, -1)
    expect_error(lambda: source_bsp.read_source_header(bytes(bad), "neg.bsp"), source_bsp.BspHeaderError,
                 "negative lump", "negative")
    # A compressed lump whose unpacked size and stream sizes disagree.
    bad = bytearray(raw)
    lz = b"LZMA" + struct.pack("<II", 42, 10) + bytes([0]) * 5 + b"z" * 10
    bad += lz
    struct.pack_into("<iii4s", bad, 8 + 4 * 16, len(raw), len(lz), 0, struct.pack("<i", 42))
    expect_error(lambda: source_bsp.read_source_header(bytes(bad), "lz.bsp").lump(4),
                 source_bsp.BspHeaderError, "bad LZMA", "corrupt")
    bad = bytearray(raw)
    lz = b"LZMA" + struct.pack("<II", 42, 100) + bytes([0]) * 5
    bad += lz
    struct.pack_into("<iii4s", bad, 8 + 4 * 16, len(raw), len(lz), 0, struct.pack("<i", 42))
    expect_error(lambda: source_bsp.read_source_header(bytes(bad), "lz2.bsp").lump(4),
                 source_bsp.BspHeaderError, "truncated LZMA stream", "truncated")

    # GoldSrc v30 header and lumps.
    g = bytearray(4 + 15 * 8)
    struct.pack_into("<i", g, 0, 30)
    g += b"gold"
    struct.pack_into("<ii", g, 4 + 2 * 8, len(g) - 4, 4)
    gh = source_bsp.read_goldsrc_header(bytes(g), "hl.bsp")
    check(gh.version == 30 and gh.lump(2) == b"gold", "GoldSrc header and lump")
    expect_error(lambda: source_bsp.read_goldsrc_header(bytes(g)[:20], "hl.bsp"),
                 source_bsp.BspHeaderError, "short GoldSrc header", "truncated")
    bad = bytearray(g)
    struct.pack_into("<i", bad, 0, 29)
    expect_error(lambda: source_bsp.read_goldsrc_header(bytes(bad), "hl.bsp"), source_bsp.BspHeaderError,
                 "bad GoldSrc version", "not a Half-Life BSP")
    bad = bytearray(g)
    struct.pack_into("<ii", bad, 4 + 1 * 8, 50000, 4)
    expect_error(lambda: source_bsp.read_goldsrc_header(bytes(bad), "hl.bsp"), source_bsp.BspHeaderError,
                 "GoldSrc lump outside", "outside")


def build_wav(pcm, bits, channels=1, rate=22050, tag=1, block_align=None, extra_fmt=b""):
    block = block_align if block_align is not None else channels * (bits // 8)
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * block, block, bits) + extra_fmt
    body = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    if len(fmt) & 1:
        body += b"\0"
    body += b"data" + struct.pack("<I", len(pcm)) + pcm
    if len(pcm) & 1:
        body += b"\0"
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def test_wav_strict_reader():
    pcm = struct.pack("<2h", 16384, -32768)
    s, rate = audio.read_wav(build_wav(pcm, 16))
    check(rate == 22050 and len(s) == 2 and abs(float(s[0]) - 0.5) < 1e-6 and float(s[1]) == -1.0,
          "strict WAV PCM 16 decode")

    pcm24 = b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in (8388607, -8388608, 4194304))
    s, _ = audio.read_wav(build_wav(pcm24, 24))
    check(len(s) == 3 and abs(float(s[2]) - 0.5) < 1e-5, "strict WAV PCM 24 decode")

    ext = struct.pack("<HHI", 22, 24, 0) + struct.pack("<H", 1) + b"\0" * 14
    s, _ = audio.read_wav(build_wav(pcm24, 24, channels=1, tag=0xFFFE, extra_fmt=ext))
    check(len(s) == 3, "strict WAV extensible decode")

    f = build_wav(struct.pack("<2f", 0.25, -0.5), 32, tag=3, rate=48000)
    s, rate = audio.read_wav(f)
    check(rate == 48000 and abs(float(s[0]) - 0.25) < 1e-6 and abs(float(s[1]) + 0.5) < 1e-6,
          "strict WAV float decode")

    # Compatibility wrapper still returns None for bad/unsupported data.
    check(sounds.decode_wav(b"not a wave") is None, "compat decode_wav returns None on bad input")
    check(sounds.decode_wav(build_wav(pcm, 16))[1] == 22050, "compat decode_wav uses strict reader")

    good = build_wav(pcm, 16)
    cases = [
        ("short file", b"RIFF", "truncated"),
        ("not wave", b"XXXX" + good[4:], "not a RIFF/WAVE"),
        ("riff too large", good[:4] + struct.pack("<I", len(good) + 20) + good[8:], "truncated"),
        ("file shorter than riff", good[:-10], "truncated"),
    ]
    for label, blob, msg in cases:
        expect_error(lambda blob=blob: audio.read_wav(blob), audio.AudioFormatError, label, msg)
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    over_body = b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", 50) + pcm
    over = b"RIFF" + struct.pack("<I", 4 + len(over_body)) + b"WAVE" + over_body
    expect_error(lambda: audio.read_wav(over), audio.AudioFormatError, "chunk past end", "passes the end")
    # No data chunk.
    no_data = b"RIFF" + struct.pack("<I", 4 + 24) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + \
        struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    expect_error(lambda: audio.read_wav(no_data), audio.AudioFormatError, "missing data", "no data")
    # Duplicate fmt chunk.
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    dup = b"fmt " + struct.pack("<I", 16) + fmt + b"fmt " + struct.pack("<I", 16) + fmt
    blob = b"RIFF" + struct.pack("<I", 4 + len(dup) + 8) + b"WAVE" + dup + b"data" + struct.pack("<I", 0)
    expect_error(lambda: audio.read_wav(blob), audio.AudioFormatError, "duplicate fmt", "more than one fmt")
    # Bad channel count and unsupported format.
    expect_error(lambda: audio.read_wav(build_wav(pcm, 16, channels=0, block_align=0)),
                 audio.AudioFormatError, "zero channels", "channel count")
    expect_error(lambda: audio.read_wav(build_wav(pcm, 16, tag=99)), audio.AudioFormatError,
                 "unsupported format", "unsupported WAV format")
    # Bad ADPCM coefficient table and tiny block align.
    adpcm_fmt = struct.pack("<HH", 0, 100) + b"\0" * 4
    expect_error(lambda: audio.read_wav(build_wav(b"\0" * 32, 4, tag=2, block_align=10,
                                                   extra_fmt=adpcm_fmt)),
                 audio.AudioFormatError, "ADPCM coefficients", "coefficient")
    expect_error(lambda: audio.read_wav(build_wav(pcm, 16, block_align=1)),
                 audio.AudioFormatError, "tiny block align", "block align")


def main():
    tests = [test_vpk_reader, test_bsp_header_reader, test_wav_strict_reader]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} source format tests passed")


if __name__ == "__main__":
    main()
