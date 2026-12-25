#!/usr/bin/env python3
"""Tests for the materials and textures pipeline (rewrite phase 5).

Covers the strict VTF/VMT readers, all VTF formats, VMT patches and material
errors, content-hash caching, missing-asset reports, linear-light resize and
mipmaps, perceptual alpha-aware palette quantisation, PSP swizzled output and
role/screen-area texture sizing.

Run from the retcons-mod folder:
    python3 tools/tests/test_texture_pipeline.py
"""

import os
import struct
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from bspconv import materials, pspimage  # noqa: E402
from bspconv.source.vmt import SourceFormatError as VmtError, parse_keyvalues, read_vmt  # noqa: E402
from bspconv.source.vtf import (  # noqa: E402
    FMT_A8,
    FMT_ABGR8888,
    FMT_ARGB8888,
    FMT_BGR565,
    FMT_BGR888,
    FMT_BGR888_BLUESCREEN,
    FMT_BGRA4444,
    FMT_BGRA5551,
    FMT_BGRA8888,
    FMT_BGRX5551,
    FMT_BGRX8888,
    FMT_DXT1,
    FMT_DXT1_ONEBITALPHA,
    FMT_DXT3,
    FMT_DXT5,
    FMT_I8,
    FMT_IA88,
    FMT_R32F,
    FMT_RGBA16161616,
    FMT_RGBA16161616F,
    FMT_RGBA32323232F,
    FMT_RGBA8888,
    FMT_RGB323232F,
    FMT_RGB565,
    FMT_RGB888,
    FMT_RGB888_BLUESCREEN,
    FMT_UV88,
    FMT_UVLX8888,
    FMT_UVWQ8888,
    SUPPORTED_FORMATS,
    SourceFormatError,
    VtfFile,
    _mip_size,
)
from bspconv.texture import color, importance, mipmap, palette, resize  # noqa: E402
from bspconv.texture.loader import TextureCache, TextureReport  # noqa: E402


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


def build_vtf(fmt, width, height, levels=None, raw=None, version=(7, 2), flags=0, frames=1,
              first_frame=0, depth=1, low_format=-1, low_w=0, low_h=0, header_size=None):
    """Builds a small VTF. levels are largest first; storage is smallest first."""
    if levels is None:
        levels = [raw]
    if isinstance(levels, (bytes, bytearray)):
        levels = [bytes(levels)]
    minor = version[1]
    default_header = 80 if minor >= 2 else 64
    header_len = default_header if header_size is None else header_size
    header = bytearray(header_len)
    header[0:4] = b"VTF\0"
    struct.pack_into("<3I", header, 4, version[0], version[1], header_len)
    struct.pack_into("<HHIHH", header, 16, width, height, flags, frames, first_frame)
    struct.pack_into("<3f", header, 32, 1.0, 0.5, 0.25)
    struct.pack_into("<i", header, 52, fmt)
    header[56] = len(levels)
    struct.pack_into("<i", header, 57, low_format)
    header[61] = low_w
    header[62] = low_h
    if minor >= 2:
        struct.pack_into("<H", header, 63, depth)
    body = b"".join(bytes(level) for level in reversed(levels))
    return bytes(header) + body


def mip_payload(fmt, w, h, pixel):
    """Raw bytes for one solid-colour mip of fmt at w x h."""
    size = _mip_size(fmt, w, h)
    if fmt in (FMT_DXT1, FMT_DXT1_ONEBITALPHA):
        return (pixel * ((size + 7) // 8))[:size]
    if fmt in (FMT_DXT3, FMT_DXT5):
        return (pixel * ((size + 15) // 16))[:size]
    return bytes(pixel) * max(1, size // len(pixel)) if len(pixel) <= size else bytes(pixel[:size])


def single_pixel_raw(fmt):
    """(raw bytes for a 4x4 mip, expected RGBA tuple or None) for every supported format."""
    n = 16
    if fmt == FMT_RGBA8888:
        return bytes((10, 20, 30, 40)) * n, (10, 20, 30, 40)
    if fmt == FMT_ABGR8888:
        return bytes((40, 30, 20, 10)) * n, (10, 20, 30, 40)
    if fmt == FMT_ARGB8888:
        return bytes((40, 10, 20, 30)) * n, (10, 20, 30, 40)
    if fmt == FMT_BGRA8888:
        return bytes((30, 20, 10, 40)) * n, (10, 20, 30, 40)
    if fmt == FMT_BGRX8888:
        return bytes((30, 20, 10, 0)) * n, (10, 20, 30, 255)
    if fmt == FMT_RGB888:
        return bytes((10, 20, 30)) * n, (10, 20, 30, 255)
    if fmt == FMT_BGR888:
        return bytes((30, 20, 10)) * n, (10, 20, 30, 255)
    if fmt == FMT_RGB888_BLUESCREEN:
        return bytes((0, 0, 255)) * n, (0, 0, 255, 0)
    if fmt == FMT_BGR888_BLUESCREEN:
        return bytes((255, 0, 0)) * n, (0, 0, 255, 0)
    if fmt == FMT_RGB565:
        return struct.pack("<H", 0xF800) * n, (255, 0, 0, 255)
    if fmt == FMT_BGR565:
        return struct.pack("<H", 0xF800) * n, (0, 0, 255, 255)
    if fmt == FMT_BGRX5551:
        return struct.pack("<H", 0x7C00) * n, (255, 0, 0, 255)
    if fmt == FMT_BGRA5551:
        return struct.pack("<H", 0xFC00) * n, (255, 0, 0, 255)
    if fmt == FMT_BGRA4444:
        return struct.pack("<H", (15 << 12) | (10 << 8) | (5 << 4) | 1) * n, (170, 85, 17, 255)
    if fmt == FMT_I8:
        return bytes((80,)) * n, (80, 80, 80, 255)
    if fmt == FMT_IA88:
        return bytes((80, 128)) * n, (80, 80, 80, 128)
    if fmt == FMT_A8:
        return bytes((128,)) * n, (255, 255, 255, 128)
    if fmt == FMT_UV88:
        return bytes((10, 20)) * n, (10, 20, 0, 255)
    if fmt in (FMT_UVWQ8888, FMT_UVLX8888):
        return bytes((1, 2, 3, 4)) * n, (1, 2, 3, 4)
    if fmt == FMT_RGBA16161616:
        return struct.pack("<4H", 65535, 0, 32768, 65535) * n, (255, 0, 128, 255)
    if fmt == FMT_RGBA16161616F:
        raw = struct.pack("<4e", 1.0, 0.25, 0.0, 0.5) * n
        return raw, (255, 137, 0, 128)
    if fmt == FMT_R32F:
        return struct.pack("<f", 0.5) * n, (188, 188, 188, 255)
    if fmt == FMT_RGB323232F:
        return struct.pack("<3f", 0.0, 0.5, 1.0) * n, (0, 188, 255, 255)
    if fmt == FMT_RGBA32323232F:
        return struct.pack("<4f", 0.0, 0.5, 1.0, 0.25) * n, (0, 188, 255, 64)
    if fmt in (FMT_DXT1, FMT_DXT1_ONEBITALPHA):
        return struct.pack("<HHI", 0xF800, 0, 0), (255, 0, 0, 255)
    if fmt == FMT_DXT3:
        return b"\xff" * 8 + struct.pack("<HHI", 0xF800, 0, 0), (255, 0, 0, 255)
    if fmt == FMT_DXT5:
        return bytes((255, 255, 0, 0, 0, 0, 0, 0)) + struct.pack("<HHI", 0xF800, 0, 0), (255, 0, 0, 255)
    raise AssertionError(f"no test raw for format {fmt}")


def test_vtf_versions_formats_and_mips():
    seen = set()
    for fmt in sorted(SUPPORTED_FORMATS):
        raw, expected = single_pixel_raw(fmt)
        seen.add(fmt)
        img = VtfFile(build_vtf(fmt, 4, 4, raw=raw), f"fmt{fmt}.vtf").decode()
        check(img.size == (4, 4) and img.mode == "RGBA", f"format {fmt} size/mode")
        got = img.getpixel((0, 0))
        if fmt in (FMT_RGBA16161616F,):
            check(abs(got[1] - expected[1]) <= 1, f"format {fmt} sRGB red: {got}")
            check(got[0] == 255 and got[2] == 0 and got[3] == 128, f"format {fmt} channels: {got}")
        elif fmt in (FMT_R32F, FMT_RGB323232F):
            check(abs(got[0] - expected[0]) <= 1 and abs(got[1] - expected[1]) <= 1
                  and got[2] == expected[2] and got[3] == expected[3], f"format {fmt} channels: {got}")
        elif fmt == FMT_RGBA16161616:
            check(got[0] == 255 and got[1] == 0 and abs(got[2] - 128) <= 1 and got[3] == 255,
                  f"format {fmt} 16-bit decode: {got}")
        else:
            check(got == expected, f"format {fmt} pixel: {got} != {expected}")
    check(seen == SUPPORTED_FORMATS, f"all supported formats tested: missing {SUPPORTED_FORMATS - seen}")

    for version in ((7, 1), (7, 2), (7, 3), (7, 5)):
        data = build_vtf(FMT_RGBA8888, 2, 2, raw=bytes((1, 2, 3, 4)) * 4, version=version)
        vtf = VtfFile(data, "ver.vtf")
        check(vtf.version == version and vtf.decode().getpixel((0, 0)) == (1, 2, 3, 4),
              f"VTF version {version} decodes")

    # Two mips: smallest stored first in the file, largest decoded at level 0.
    red = bytes((255, 0, 0, 255)) * 16
    blue = bytes((0, 0, 255, 255)) * 4
    vtf = VtfFile(build_vtf(FMT_RGBA8888, 4, 4, levels=[red, blue], version=(7, 5)), "mips.vtf")
    check(vtf.mip_count == 2 and vtf.pick_level(4) == 0 and vtf.pick_level(2) == 1,
          "mip level selection")
    check(vtf.decode(0).getpixel((0, 0)) == (255, 0, 0, 255), "mip 0 is largest")
    check(vtf.decode(1).getpixel((0, 0)) == (0, 0, 255, 255), "mip 1 is smallest")
    lin = vtf.decode_linear(0)
    check(abs(float(lin[0, 0, 0]) - 1.0) < 1e-5 and float(lin[0, 0, 2]) == 0.0,
          "decode_linear gives linear RGB")

    # A 2x2 DXT1 mip still decodes (blocks are padded and cropped).
    small = VtfFile(build_vtf(FMT_DXT1, 2, 2, raw=struct.pack("<HHI", 0xF800, 0, 0)), "dxt.vtf")
    check(small.decode().size == (2, 2) and small.decode().getpixel((1, 1)) == (255, 0, 0, 255),
          "DXT1 crops padded blocks")

    # Strict errors: magic, version, header, format, mip count, truncation and bad indices.
    good = build_vtf(FMT_RGBA8888, 2, 2, raw=bytes(16))
    expect_error(lambda: VtfFile(b"XXXX" + good[4:]), SourceFormatError, "bad magic", "VTF")
    bad = bytearray(good)
    struct.pack_into("<I", bad, 4, 6)
    expect_error(lambda: VtfFile(bytes(bad)), SourceFormatError, "bad version", "version")
    bad = bytearray(good)
    struct.pack_into("<I", bad, 12, 9999)
    expect_error(lambda: VtfFile(bytes(bad)), SourceFormatError, "bad header size", "header")
    bad = bytearray(good)
    struct.pack_into("<H", bad, 16, 0)
    expect_error(lambda: VtfFile(bytes(bad)), SourceFormatError, "zero width", "size")
    bad = bytearray(good)
    struct.pack_into("<i", bad, 52, 30)
    expect_error(lambda: VtfFile(bytes(bad)), SourceFormatError, "bad format", "format")
    bad = bytearray(good)
    bad[56] = 0
    expect_error(lambda: VtfFile(bytes(bad)), SourceFormatError, "bad mip count", "mip")
    expect_error(lambda: VtfFile(good[:90]), SourceFormatError, "truncated image", "truncated")
    expect_error(lambda: VtfFile(good[:40]), SourceFormatError, "truncated header", "out of range")
    env_raw = bytes((1, 2, 3, 4)) * (16 * 16 * 7)
    vtf = VtfFile(build_vtf(FMT_RGBA8888, 16, 16, raw=env_raw, flags=0x4000,
                            version=(7, 2)), "env.vtf")
    check(vtf.faces == 7, "pre-7.5 envmap has seven faces")
    check(vtf.decode(0, face=6).getpixel((0, 0)) == (1, 2, 3, 4), "envmap face 6 decodes")
    expect_error(lambda: vtf.decode(0, face=7), SourceFormatError, "face out of range", "face")
    expect_error(lambda: vtf.decode(2), SourceFormatError, "level out of range", "mip level")
    check(VtfFile(build_vtf(FMT_RGBA8888, 2, 2, raw=bytes(16)), "one.vtf").decode is not None,
          "one mip VTF")


class MemoryFS:
    def __init__(self, files):
        self.files = {key.lower(): value for key, value in files.items()}

    def read(self, path):
        return self.files.get(path.lower())


def test_vmt_reader_and_patches():
    vmt = read_vmt(b'"LightmappedGeneric"\n{\n "$basetexture" "models/a"\n "$nocull" "1"\n}', "a.vmt")
    check(vmt.shader == "lightmappedgeneric" and vmt.params["$basetexture"] == "models/a",
          "strict VMT reader returns shader and params")
    kv = parse_keyvalues(b'"A" { "Key" "first" "key" "second" "$color" "{1 0.5 0}" }', "b.vmt")
    check(kv["a"]["key"] == "first" and kv["a"]["$color"] == "{1 0.5 0}",
          "KeyValues lower-case keys, first value wins and braced values survive")
    check(read_vmt(b'\xef\xbb\xbf"A" { "x" "y" }', "bom.vmt").shader == "a", "UTF-8 BOM is skipped")
    expect_error(lambda: read_vmt(b"", "empty.vmt"), VmtError, "empty VMT", "empty")
    expect_error(lambda: read_vmt(b'"A" { "x" "unterminated', "bad.vmt"), VmtError,
                 "unterminated quote", "unterminated")
    expect_error(lambda: read_vmt(b'"A" { "x" "y"', "bad.vmt"), VmtError, "missing brace", "missing")
    expect_error(lambda: read_vmt(b'"A" { "x" "y" } }', "bad.vmt"), VmtError, "extra brace", "unexpected")
    expect_error(lambda: read_vmt(b'"A" "value"', "bad.vmt"), VmtError, "no block", "block")

    fs = MemoryFS({
        "materials/models/base.vmt": b'''"LightmappedGeneric" { "$basetexture" "models/basetex" "$nocull" "0" }''',
        "materials/models/patched.vmt": b'''"patch"
        {
            "include" "models/base"
            "insert" { "$basetexture" "models/ignored" "$nocull" "1" }
            "replace" { "$basetexture" "materials\\\\models\\\\final.vtf" "$color2" "1 0.5 0" }
        }''',
    })
    mat = materials.MaterialLoader(fs, log=None).get("models/patched", requester="models/patched.mdl")
    check(mat.shader == "lightmappedgeneric" and mat.base_texture == "models/final",
          "patch resolves base shader and cleaned basetexture")
    check(mat.tint is not None and abs(mat.tint[1] - 0.5) < 1e-6, "patch replace applies color2")


def test_material_loader_cache_and_report():
    tex = build_vtf(FMT_RGBA8888, 4, 4, version=(7, 5),
                    levels=[bytes((200, 60, 40, 255)) * 16, bytes((200, 60, 40, 255)) * 4])
    fs = MemoryFS({
        "materials/models/good.vmt": b'''"LightmappedGeneric" {
            "$basetexture" "models/goodtex" "$alphatest" "1" "$translucent" "0"
            "$nocull" "1" "$color2" "1 0.5 0" "$alpha" "0.5" }''',
        "materials/models/goodtex.vtf": tex,
        "materials/models/cache1.vmt": b'"UnlitGeneric" { "$basetexture" "models/shared1" }',
        "materials/models/cache2.vmt": b'"UnlitGeneric" { "$basetexture" "models/shared2" }',
        "materials/models/shared1.vtf": tex,
        "materials/models/shared2.vtf": tex,
        "materials/models/notexture.vmt": b'"UnlitGeneric" { "$basetexture" "models/nothere" }',
        "materials/models/bad.vmt": b'"Broken" { "$basetexture" "x" ',
        "materials/models/badtex.vmt": b'"UnlitGeneric" { "$basetexture" "models/corrupt" }',
        "materials/models/corrupt.vtf": b"VTF\0" + b"\0" * 20,
        "materials/models/blank.vmt": b'"UnlitGeneric" { "$basetexture" "" }',
    })
    warnings = []
    loader = materials.MaterialLoader(fs, log=warnings.append)
    requester = "models/props_c17/can.mdl"
    good = loader.get("models/good", requester=requester)
    check(good.base_texture == "models/goodtex" and good.alphatest and not good.translucent
          and good.nocull and abs(good.alpha - 0.5) < 1e-6, "material fields are parsed")
    img = loader.load_texture(good, 32, requester=requester)
    check(img is not None and img.size == (4, 4) and img.getpixel((0, 0))[0] > 150,
          "valid material loads its texture")
    check(not loader.report.issues, "valid material has no report issues")

    missing_mat = loader.get("models/missing", requester=requester)
    check(missing_mat.error and "missing" in missing_mat.error, "missing VMT sets material error")
    check(loader.load_texture(missing_mat, 32, requester=requester) is None,
          "missing material has no texture")
    bad_mat = loader.get("models/bad", requester=requester)
    check(bad_mat.error is not None and "materials/models/bad.vmt" in bad_mat.error,
          "bad VMT sets material error")
    missing_tex = loader.get("models/notexture", requester=requester)
    check(loader.load_texture(missing_tex, 32, requester=requester) is None,
          "missing VTF returns no image")
    bad_tex = loader.get("models/badtex", requester=requester)
    check(loader.load_texture(bad_tex, 32, requester=requester) is None,
          "corrupt VTF returns no image")
    blank = loader.get("models/blank", requester=requester)
    check(loader.load_texture(blank, 32, requester=requester) is None,
          "material without basetexture returns no image")

    # Every missing or bad asset is reported with the model that asked.
    report = loader.report
    check(len(report.missing_materials) == 2, f"two missing/bad materials: {report.issues}")
    check(any(issue.name == "models/missing" and issue.requester == requester
              for issue in report.missing_materials), "missing material keeps requester")
    check(any(issue.name == "models/bad" and issue.requester == requester
              for issue in report.missing_materials), "bad material keeps requester")
    check(any(issue.name == "models/nothere" and issue.requester == requester
              for issue in report.missing_textures), "missing texture keeps requester")
    check(any(issue.name == "models/corrupt" and issue.requester == requester
              for issue in report.decode_errors), "corrupt texture is a decode error")
    check(any(issue.name == "models/blank" for issue in report.missing_textures),
          "material without basetexture is reported")
    check(len(warnings) >= 4 and all("warning:" in line for line in warnings),
          "clear warnings are logged")
    # A second model asking for the same missing material gets its own report entry.
    loader.load_texture(missing_mat, 16, requester="maps/test.bsp")
    check(any(issue.name == "models/missing" and issue.requester == "maps/test.bsp"
              for issue in report.missing_materials), "requester is reported per asset")

    # Content-hash cache: two different VTF paths with the same bytes decode once.
    a = loader.get("models/cache1", requester="a.mdl")
    b = loader.get("models/cache2", requester="b.mdl")
    img_a = loader.load_texture(a, 16, requester="a.mdl")
    img_b = loader.load_texture(b, 16, requester="b.mdl")
    check(img_a is not None and img_b is not None and img_a.size == img_b.size == (4, 4),
          "cached textures load")
    stats = loader.texture_cache.stats()
    check(stats["vtf_loads"] == 1 and stats["vtf_hits"] == 2 and stats["decode_misses"] == 1
          and stats["decode_hits"] == 2 and stats["vtf_entries"] == 1 and stats["image_entries"] == 1,
          f"same VTF content across three paths is decoded once: {stats}")
    again = loader.load_texture(a, 16, requester="a.mdl")
    check(again.tobytes() == img_a.tobytes() and loader.texture_cache.stats()["decode_hits"] == 3,
          "same content and level reuses the decoded image")

    # End-to-end material -> texture -> PSP T8 output.
    pt = pspimage.convert(loader.load_texture(good, 32, requester=requester), 32,
                          good.alphatest or good.translucent)
    check(isinstance(pt, pspimage.PspTexture) and len(pt.clut) == 1024,
          "converted texture has a 256-entry PSP CLUT")
    check(pt.width == 16 and pt.height == 8 and len(pt.levels[0]) == 128,
          "small VTF becomes a valid minimum-size T8 texture")


def test_linear_resize_mips_and_palette():
    # Black and white pixels average to sRGB 188 in linear light, not 128.
    arr = np.zeros((1, 2, 4), np.uint8)
    arr[0, 0] = (0, 0, 0, 255)
    arr[0, 1] = (255, 255, 255, 255)
    out = resize.resize_array(arr, (1, 1), Image.Resampling.BOX, keep_alpha=False)
    check(abs(int(out[0, 0, 0]) - 188) <= 2, f"linear-light average is about 188, got {out[0, 0]}")
    check(abs(float(color.srgb_to_linear(0.5)) - 0.214) < 0.01, "sRGB 0.5 -> linear 0.214")
    check(abs(float(color.linear_to_srgb(0.5)) - 0.735) < 0.01, "linear 0.5 -> sRGB 0.735")

    # Premultiplied linear resize does not tint edges with hidden transparent colour.
    rgba = np.zeros((16, 32, 4), np.uint8)
    rgba[:, :19] = (255, 0, 0, 255)
    rgba[:, 19:] = (0, 255, 0, 0)
    small = resize.resize_array(rgba, (16, 8), Image.Resampling.BOX, keep_alpha=True)
    partial = small[(small[..., 3] > 0) & (small[..., 3] < 255)]
    check(len(partial) > 0 and np.all(partial[:, 0] > partial[:, 1] + 20),
          "transparent hidden green does not bleed into red edges")

    check(mipmap.mip_sizes(64, 32, 5) == [(64, 32), (32, 16), (16, 8)],
          "PSP mip sizes stop at 16x8")
    img = Image.new("RGBA", (32, 16), (40, 120, 200, 255))
    chain = mipmap.build_mip_chain(img, max_levels=2)
    check([im.size for im in chain] == [(32, 16), (16, 8)], "mip chain sizes")

    # More than 256 colours forces quantisation; transparent pixels share one entry.
    rng = np.random.default_rng(3)
    pixels = np.empty((4096, 4), np.uint8)
    pixels[:, :3] = rng.integers(0, 256, (4096, 3), dtype=np.uint8)
    pixels[:, 3] = rng.integers(1, 256, 4096, dtype=np.uint8)
    pixels[:128, 3] = 0
    pal, exact = palette.quantize_rgba(pixels, 256, keep_alpha=True)
    check(exact is None and pal.shape == (256, 4), "large colour set is quantised to 256 entries")
    check(np.all(pal[-1] == (0, 0, 0, 0)), "transparent entry is reserved")
    idx = palette._assign_image(pixels.reshape(64, 64, 4), pal, keep_alpha=True)
    transparent = np.unique(idx[:2])
    check(len(transparent) == 1 and pal[transparent[0], 3] == 0,
          "all fully transparent pixels share one zero-alpha entry")

    # Perceptual Lab matching: sRGB 128 is closer to white than black in Lab,
    # though plain RGB distance would pick black.
    which = palette.assign_rgba([(128, 128, 128, 255)], [(0, 0, 0, 255), (255, 255, 255, 255)])
    check(int(which[0]) == 1, "palette matching uses perceptual Lab distance")
    # Alpha-aware matching: an opaque dark red beats a transparent exact RGB match.
    which = palette.assign_rgba([(100, 0, 0, 255)], [(100, 0, 0, 0), (60, 0, 0, 255)])
    check(int(which[0]) == 1, "palette matching penalises alpha error")

    # Fewer colours than the limit keep exact colours and indices.
    exact_pixels = np.array([(10, 20, 30, 255), (10, 20, 30, 255), (200, 100, 50, 128),
                             (0, 0, 0, 0)], np.uint8)
    pal, exact = palette.quantize_rgba(exact_pixels, 16, keep_alpha=True)
    check(exact is not None and pal.shape == (16, 4), "small unique colour set is exact")
    check([tuple(pal[i]) for i in exact[:3]] == [(10, 20, 30, 255), (10, 20, 30, 255), (200, 100, 50, 128)],
          "exact colours are preserved")

    # Alpha levels are kept as separate palette entries during quantisation.
    levels = np.array([(220, 30, 30, a) for a in (0, 32, 64, 96, 128, 160, 192, 224, 255)] * 20,
                      np.uint8)
    pal, exact = palette.quantize_rgba(levels, 4, keep_alpha=True, iterations=2)
    check(exact is None and len(np.unique(pal[:, 3])) > 1 and np.any(pal[:, 3] == 0),
          f"quantisation keeps alpha levels: {pal.tolist()}")

    # Shared CLUT across mip levels and valid PSP swizzle shapes.
    grad = np.zeros((32, 64, 4), np.uint8)
    yy, xx = np.mgrid[0:32, 0:64]
    grad[..., 0] = (xx * 4) % 256
    grad[..., 1] = (yy * 8) % 256
    grad[..., 2] = ((xx + yy) * 3) % 256
    grad[..., 3] = 255
    grad[:4, :4, 3] = 0
    pt = pspimage.convert(Image.fromarray(grad, "RGBA"), 64, True, max_levels=3)
    check(pt.width == 64 and pt.height == 32 and len(pt.levels) == 3,
          "64x32 texture builds three mip levels")
    check([len(level) for level in pt.levels] == [64 * 32, 32 * 16, 16 * 8],
          "swizzled levels have w*h bytes")
    check(len(pt.clut) == 1024, "one 256-entry CLUT is shared by all mips")
    base = np.frombuffer(pt.levels[0], np.uint8).reshape(32 // 8, 64 // 16, 8, 16).transpose(0, 2, 1, 3)
    base = base.reshape(32, 64)
    clut = np.frombuffer(pt.clut, np.uint8).reshape(256, 4)
    check(len(np.unique(base[:4, :4])) == 1 and clut[base[0, 0], 3] == 0,
          "transparent corner uses the zero-alpha entry after swizzle")


def test_texture_importance():
    check(importance.role_for_material("models/characters/hands/skin") == "hand",
          "hand/skin material role")
    check(importance.role_for_material("models/characters/face/head") == "face", "face material role")
    check(importance.role_for_material("metal/trim_01", default="map") == "trim", "trim material role")
    check(importance.role_for_material("skybox/sky_rt", default="map") == "sky", "sky material role")
    check(importance.role_for_material("models/weapons/v_pistol/slide", default="prop") == "viewmodel",
          "viewmodel material role")
    check(importance.role_for_material("hooks/surface_trim_01", default="map") == "trim",
          "trim token beats the face substring in surface")
    check(importance.role_for_material("metal/surface_01", default="map") == "map",
          "surface is not mistaken for a face")
    check(importance.role_for_material("props/crate", default="prop") == "prop",
          "default material role")

    hand = importance.choose_texture_size("hand", 64, screen_area=0.25)
    face = importance.choose_texture_size("face", 64, screen_area=0.25)
    prop = importance.choose_texture_size("prop", 64, screen_area=0.25)
    distant = importance.choose_texture_size("prop", 64, screen_area=0.01)
    check(hand == face == prop == 64, "hands, faces and normal props keep the base limit")
    check(distant < prop and hand > distant, "distant prop gets less than hands")
    check(importance.choose_texture_size("hand", 64, screen_area=0.01)
          > importance.choose_texture_size("prop", 64, screen_area=0.01),
          "hands keep more space than distant props")
    large_map = importance.choose_texture_size("map", 64, screen_area=1.0)
    small_trim = importance.choose_texture_size("trim", 64, screen_area=0.01)
    check(large_map == 64 and small_trim == 16 and large_map > small_trim,
          f"large map material beats small trim: {large_map} vs {small_trim}")
    check(importance.choose_texture_size("hand", 128, source_size=(32, 64)) == 64,
          "texture size is capped by the source size")
    check(importance.choose_texture_size("prop", 64, source_size=(48, 48)) == 32,
          "source cap rounds down to a power of two")
    check(importance.importance_score("hand", screen_area=0.25)
          > importance.importance_score("prop", screen_area=0.01),
          "importance score ranks hands over distant props")


def main():
    tests = [
        test_vtf_versions_formats_and_mips,
        test_vmt_reader_and_patches,
        test_material_loader_cache_and_report,
        test_linear_resize_mips_and_palette,
        test_texture_importance,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} texture pipeline tests passed")


if __name__ == "__main__":
    main()
