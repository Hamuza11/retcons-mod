#!/usr/bin/env python3
"""Self-test for converter quality helpers. Needs no Valve game data.

Run from the retcons-mod folder:
    python3 tools/tests/test_converter.py

It checks alpha texture palettes and premultiplied mip levels (pspimage), float VTF formats,
24/32-bit PCM and 64-bit float WAV decoding, and VMT patch path and texture path handling.
"""

import os
import struct
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from bspconv import convert, materials, pmap, pspimage, sounds, vtf  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def unswizzle(level, w, h):
    idx = np.frombuffer(level, dtype=np.uint8)
    return idx.reshape(h // 8, w // 16, 8, 16).transpose(0, 2, 1, 3).reshape(h, w)


def test_alpha_palette_cleanup():
    rng = np.random.default_rng(7)
    arr = np.zeros((32, 32, 4), dtype=np.uint8)
    colors = [(220, 30, 30), (30, 200, 30), (30, 30, 220), (220, 200, 30)]
    for qi, rgb in enumerate(colors):
        r, c = divmod(qi, 2)
        arr[r * 16 : (r + 1) * 16, c * 8 : (c + 1) * 8, :3] = rgb
        arr[r * 16 : (r + 1) * 16, c * 8 : (c + 1) * 8, 3] = 255
    arr[:, 16:, :3] = rng.integers(0, 256, (32, 16, 3), dtype=np.uint8)
    arr[:, 16:, 3] = 0
    pt = pspimage.convert(Image.fromarray(arr, "RGBA"), 64, True, max_levels=1)
    idx = unswizzle(pt.levels[0], pt.width, pt.height)
    pal = np.frombuffer(pt.clut, dtype=np.uint8).reshape(256, 4)
    transparent = np.unique(idx[:, 16:])
    check(len(transparent) == 1, "all fully transparent pixels share one palette entry")
    check(pal[transparent[0], 3] == 0, "the shared transparent palette entry has alpha 0")
    check(np.all(pal[idx[:, :16], 3] == 255), "opaque pixels stay opaque")
    for qi, rgb in enumerate(colors):
        r, c = divmod(qi, 2)
        got = pal[idx[r * 16 + 8, c * 8 + 4], :3]
        check(tuple(got) == rgb, "solid RGB colours survive palette refinement")


def test_alpha_mip_premultiply():
    arr = np.zeros((16, 32, 4), dtype=np.uint8)
    arr[:, :19] = (255, 0, 0, 255)
    arr[:, 19:] = (0, 0, 255, 0)  # hidden blue in transparent pixels must not bleed into the mip
    img = Image.fromarray(arr, "RGBA")
    pt = pspimage.convert(img, 32, True, max_levels=2)
    check(len(pt.levels) == 2, "alpha texture builds a lower mip level")
    small = np.asarray(pspimage._resize_rgba(img, (16, 8), Image.Resampling.BOX))
    partial = small[(small[..., 3] > 0) & (small[..., 3] < 255)]
    check(len(partial) > 0, "alpha edge pixels exist in the resized mip")
    check(np.all(partial[:, 0] > partial[:, 2] + 20),
          "premultiplied resize keeps transparent hidden blue from tinting red edges")


def build_vtf(fmt, w, h, raw):
    header = bytearray(80)
    header[0:4] = b"VTF\0"
    struct.pack_into("<3I", header, 4, 7, 2, 80)
    struct.pack_into("<HHIHH", header, 16, w, h, 0, 1, 0)
    struct.pack_into("<i", header, 52, fmt)
    header[56] = 1  # one mip level
    struct.pack_into("<i", header, 57, -1)  # no low-res thumbnail format
    header[61] = 0
    header[62] = 0
    struct.pack_into("<H", header, 63, 1)  # depth
    return bytes(header) + raw


def test_vtf_float_formats():
    # RGBA16161616F: RGB is linear and needs gamma; alpha stays linear.
    raw = struct.pack("<4e", 1.0, 0.25, 0.0, 0.5)
    img = vtf.Vtf(build_vtf(vtf.FMT_RGBA16161616F, 1, 1, raw)).decode()
    px = img.getpixel((0, 0))
    check(px[0] == 255 and px[2] == 0 and abs(px[1] - 136) <= 1, "half-float RGB is gamma encoded")
    check(px[3] == 128, "half-float alpha stays linear")

    raw = struct.pack("<4f", 0.0, 0.25, 0.5, 1.0)
    img = vtf.Vtf(build_vtf(vtf.FMT_R32F, 2, 2, raw)).decode()
    check(img.size == (2, 2), "R32F decodes at the VTF size")
    check(img.getpixel((0, 0)) == (0, 0, 0, 255), "R32F black and opaque")
    check(abs(img.getpixel((1, 0))[0] - 136) <= 1 and img.getpixel((1, 0))[1] == img.getpixel((1, 0))[0],
          "R32F greyscale is gamma encoded")
    check(img.getpixel((1, 1)) == (255, 255, 255, 255), "R32F white and opaque")

    raw = struct.pack("<3f", 1.0, 0.25, 0.0) + struct.pack("<3f", 0.0, 0.0, 0.0) * 3
    img = vtf.Vtf(build_vtf(vtf.FMT_RGB323232F, 2, 2, raw)).decode()
    px = img.getpixel((0, 0))
    check(px[0] == 255 and abs(px[1] - 136) <= 1 and px[2] == 0 and px[3] == 255,
          "RGB323232F decodes gamma-encoded RGB as opaque")

    raw = struct.pack("<4f", 0.0, 0.0, 1.0, 0.5) * 4
    img = vtf.Vtf(build_vtf(vtf.FMT_RGBA32323232F, 2, 2, raw)).decode()
    check(img.getpixel((1, 1)) == (0, 0, 255, 128), "RGBA32323232F keeps alpha linear")


def build_wav(pcm, bits, channels=1, rate=22050, tag=1, extensible=False):
    block = channels * (bits // 8)
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * block, block, bits)
    if extensible:
        fmt += struct.pack("<HHI", 22, bits, 0) + struct.pack("<H", 1) + b"\0" * 14
    body = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    if len(fmt) & 1:
        body += b"\0"
    body += b"data" + struct.pack("<I", len(pcm)) + pcm
    if len(pcm) & 1:
        body += b"\0"
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def test_wav_bit_depths():
    vals24 = [8388607, -8388608, 4194304]
    pcm = b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in vals24)
    s, rate = sounds.decode_wav(build_wav(pcm, 24))
    check(rate == 22050 and len(s) == 3, "24-bit PCM WAV decodes")
    check(abs(float(s[0]) - 1.0) < 1e-5 and abs(float(s[1]) + 1.0) < 1e-5 and abs(float(s[2]) - 0.5) < 1e-5,
          "24-bit signed samples decode to -1..1")

    pcm = struct.pack("<3i", 2147483647, -2147483648, 1073741824)
    s, _rate = sounds.decode_wav(build_wav(pcm, 32))
    check(abs(float(s[0]) - 1.0) < 1e-5 and abs(float(s[1]) + 1.0) < 1e-5 and abs(float(s[2]) - 0.5) < 1e-5,
          "32-bit signed PCM samples decode to -1..1")

    # Stereo 24-bit through WAVE_FORMAT_EXTENSIBLE: frames are averaged to mono.
    pcm = b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in (8388607, -8388608, 0, 4194304))
    s, _rate = sounds.decode_wav(build_wav(pcm, 24, channels=2, tag=0xFFFE, extensible=True))
    check(len(s) == 2 and abs(float(s[0])) < 1e-5 and abs(float(s[1]) - 0.25) < 1e-5,
          "extensible stereo 24-bit WAV decodes and mixes to mono")

    s, _rate = sounds.decode_wav(build_wav(struct.pack("<2d", 0.5, -0.25), 64, tag=3))
    check(len(s) == 2 and abs(float(s[0]) - 0.5) < 1e-6 and abs(float(s[1]) + 0.25) < 1e-6,
          "64-bit float WAV decodes")


class MemoryFS:
    def __init__(self, files):
        self.files = {k.lower(): v for k, v in files.items()}

    def read(self, path):
        return self.files.get(path.lower())


def test_vmt_paths_and_patches():
    fs = MemoryFS({
        "materials/models/base.vmt": b'''"LightmappedGeneric"
        {
            "$basetexture" "models/original.vtf"
            "$alphatest" "1"
            "$nocull" "0"
        }''',
        "materials/models/patched.vmt": b'''"patch"
        {
            "include" "models/base"
            "insert"
            {
                "$basetexture" "materials/models/ignored.vtf"
                "$nocull" "1"
            }
            "replace"
            {
                "$basetexture" "materials\\\\models\\\\final.vtf"
                "$color2" "1 0.5 0"
            }
        }''',
    })
    mat = materials.MaterialLoader(fs).get("models/patched")
    check(mat.shader == "lightmappedgeneric", "patch keeps the base shader")
    check(mat.base_texture == "models/final", "patch include resolves without materials/ and .vmt")
    check(mat.base_texture == "models/final" and "materials/" not in mat.base_texture,
          "basetexture drops any materials/ prefix and .vtf suffix")
    check(mat.alphatest, "insert keeps a key the base material already has")
    check(not mat.nocull, "insert does not replace an existing base key")
    check(mat.tint is not None and abs(mat.tint[1] - 0.5) < 1e-6, "replace applies $color2")


def test_map_pvs_spatial_order_and_vertex_dedup():
    check(pmap.PMAP_VERSION == 7, "pmap version 7 carries the PVSM section")
    check(convert.TIERS["low"]["cell"] >= 2048.0, "low-detail maps batch in larger cells")

    # A grid of cells x 3 materials, appended in material order. Spatial PVS mapping must group
    # each cell's materials together and produce smaller coded rows.
    size = 8
    cells = [(x, y, 0) for y in range(size) for x in range(size)]
    batches = []
    for mat in range(3):
        for cell in cells:
            b = convert.Batch(mat)
            b.cell = cell
            batches.append(b)
    pvs_bit = convert.spatial_pvs_map(batches)
    check(sorted(pvs_bit) == list(range(len(batches))), "PVSM is a permutation of batch bits")
    corner_bits = sorted(pvs_bit[mat * len(cells)] for mat in range(3))
    check(corner_bits == [0, 1, 2], "a cell's batches share neighbouring PVS bits")

    row_words = (len(batches) + 31) // 32
    row_bytes = row_words * 4
    identity = list(range(len(batches)))

    def coded(bits):
        data = bytearray()
        for c in range(len(cells)):
            row = [0] * row_words
            cx, cy = c % size, c // size
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    x, y = (cx + dx) % size, (cy + dy) % size
                    cell_i = y * size + x
                    for mat in range(3):
                        bit = bits[mat * len(cells) + cell_i]
                        row[bit >> 5] |= 1 << (bit & 31)
            data.extend(struct.pack(f"<{row_words}I", *row))
        return convert.code_rows(bytes(data), row_bytes, len(cells))

    check(len(coded(pvs_bit)) < len(coded(identity)), "spatial PVS bits compress smaller under RLE")
    check(pvs_bit != identity, "PVSM differs from material-order bits")

    # Quantized duplicate vertices collapse to one, and a triangle that collapses is dropped.
    b = convert.Batch(0)
    b.mins, b.maxs = [0.0, 0.0, 0.0], [1.0, 1.0, 0.0]
    b.verts = [
        (0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0, 0.0, ()),
        (0.0, 0.0, 0xFFFFFFFF, 0.0001, 0.0, 0.0, ()),  # same after 1/16 snapping
        (0.0, 0.0, 0xFFFFFFFF, 1.0, 0.0, 0.0, ()),
        (0.0, 0.0, 0xFFFFFFFF, 0.0, 1.0, 0.0, ()),
    ]
    b.indices = [0, 1, 2, 0, 2, 3]  # the first triangle becomes degenerate
    _rec, vb, ib, _styles = convert.pack_batch(b, 0, 0, 0)
    check(len(vb) // 16 == 3, "duplicate quantized vertices are merged")
    idx = struct.unpack(f"<{len(ib) // 2}H", ib)
    check(len(idx) == 3 and len(set(idx)) == 3, "collapsed triangle is dropped")


def main():
    tests = [
        test_alpha_palette_cleanup,
        test_alpha_mip_premultiply,
        test_vtf_float_formats,
        test_wav_bit_depths,
        test_vmt_paths_and_patches,
        test_map_pvs_spatial_order_and_vertex_dedup,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} converter tests passed")


if __name__ == "__main__":
    main()
