#!/usr/bin/env python3
"""Builds a small synthetic data folder for a PPSSPP smoke test of the storage formats.

It needs no Valve files: one textured room (testroom.pmap), one core prop (Crate), two extra
props (props_x packs, icons) and a UI pack with real fonts. Every data file is written in the
current packed formats (RPKX, with PXI2 icons and PTH2 thumbnails) so the game's loaders get exercised
end to end.

Usage:
    python3 tools/tests/make_smoke_data.py OUT_DIR --font REGULAR.ttf --font-bold BOLD.ttf
Then copy psp/EBOOT.PBP into OUT_DIR and run it in PPSSPP (or tools/emu/run_ppsspp.sh).
"""

import argparse
import math
import os
import stat
import struct
import sys
import tempfile

from PIL import Image, ImageDraw

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOLS)

from bspconv import pspimage, ui as ui_mod  # noqa: E402
from bspconv.pakpack import pack_bytes  # noqa: E402
from bspconv.pmap import PmapWriter  # noqa: E402

PPAK_MAGIC = b"PPAK"
PPAK_VERSION = 1
SURF_WOOD = 1
ROOM_HALF = 256.0
ROOM_HEIGHT = 256.0


def abgr(r, g, b, a=255):
    return (a << 24) | (b << 16) | (g << 8) | r


def pattern_image(c1, c2, size=64, cell=16, border=True):
    img = Image.new("RGBA", (size, size), c1)
    d = ImageDraw.Draw(img)
    for y in range(0, size, cell):
        for x in range(0, size, cell):
            if (x // cell + y // cell) % 2:
                d.rectangle([x, y, x + cell - 1, y + cell - 1], fill=c2)
    if border:
        d.rectangle([0, 0, size - 1, size - 1], outline=(30, 30, 30, 255))
    return img


def writer_bytes(w, compress=True):
    fd, path = tempfile.mkstemp(suffix=".pak")
    os.close(fd)
    try:
        w.write(path, compress=compress)
        with open(path, "rb") as f:
            return f.read()
    finally:
        os.remove(path)


# --- Core and extra prop packs (PPAK) -------------------------------------------------------------

def build_prop(name, mins, maxs, color1, color2, mass=10.0, surface=SURF_WOOD, compress=True, quant=8):
    """One box prop with a patterned T8 texture. quant is the checker cell size in pixels."""
    sx, sy, sz = maxs[0] - mins[0], maxs[1] - mins[1], maxs[2] - mins[2]
    faces = [
        ((1, 0, 0), (maxs[0], mins[1], mins[2]), (0, sy, 0), (0, 0, sz)),
        ((-1, 0, 0), (mins[0], mins[1], mins[2]), (0, sy, 0), (0, 0, sz)),
        ((0, 1, 0), (mins[0], maxs[1], mins[2]), (sx, 0, 0), (0, 0, sz)),
        ((0, -1, 0), (mins[0], mins[1], mins[2]), (sx, 0, 0), (0, 0, sz)),
        ((0, 0, 1), (mins[0], mins[1], maxs[2]), (sx, 0, 0), (0, sy, 0)),
        ((0, 0, -1), (mins[0], mins[1], mins[2]), (sx, 0, 0), (0, sy, 0)),
    ]
    verts = bytearray()
    idx = bytearray()
    n = 0
    for normal, origin, du, dv in faces:
        corners = [(0, 0), (1, 0), (1, 1), (0, 1)]
        for cu, cv in corners:
            p = [origin[k] + du[k] * cu + dv[k] * cv for k in range(3)]
            verts += struct.pack("<8f", cu, 1.0 - cv, *normal, *p)
        idx += struct.pack("<6H", n, n + 1, n + 2, n, n + 2, n + 3)  # CCW on screen (GU_CCW)
        n += 4
    tex_img = pattern_image(color1, color2, 64, quant)
    pt = pspimage.convert(tex_img, 64, False, max_levels=1)
    txdt = pt.clut + pt.levels[0]
    w = PmapWriter(PPAK_MAGIC, PPAK_VERSION)
    w.add("MDLS", struct.pack("<32s6ff5I", name.encode()[:31], *mins, *maxs, mass, 0, 1, 12, 0, surface), 1)
    w.add("MESH", struct.pack("<4I2H", 0, n, 0, len(idx) // 2, 0, 4), 1)  # 4: no culling
    w.add("VERT", verts, n)
    w.add("INDX", idx, len(idx) // 2)
    w.add("CATS", struct.pack("<24s", b"Construction"), 1)
    w.add("TEXS", bytes(32), 1)
    w.add("TXDT", txdt, len(txdt))
    base = w.section_offset("TXDT")
    w.replace("TEXS", struct.pack("<HHBBHI5I", pt.width, pt.height, 1, 0, 0, base,
                                  base + len(pt.clut), 0, 0, 0, 0))
    return writer_bytes(w, compress)


CORE_PROPS = [
    # name, mins, maxs, colour 1, colour 2, mass
    ("Crate", (-16, -16, -16), (16, 16, 16), (150, 105, 60, 255), (188, 140, 82, 255), 10.0),
]
EXTRA_PROPS = [
    ("Extra Barrel", (-14, -14, -24), (14, 14, 24), (60, 90, 140, 255), (86, 124, 178, 255), 14.0),
    ("Extra Block", (-18, -18, -18), (18, 18, 18), (70, 130, 70, 255), (110, 170, 90, 255), 12.0),
]


def write_core_props(out_dir, compress=True):
    for name, suffix in (("props.low.ppak", ".low"), ("props.ppak", "")):
        blobs = [build_prop(p[0], p[1], p[2], p[3], p[4], p[5], compress=compress) for p in CORE_PROPS]
        with open(os.path.join(out_dir, name), "wb") as f:
            f.write(blobs[0])


def write_extras(out_dir, compress=True):
    packs = {"low": bytearray(), "high": bytearray()}
    entries = []
    icons = []
    for i, (name, mins, maxs, c1, c2, mass) in enumerate(EXTRA_PROPS):
        ofs = []
        for key in ("low", "high"):
            raw = build_prop(name, mins, maxs, c1, c2, mass, compress=False, quant=8 + i * 4)
            blob = pack_bytes(raw) if compress else raw
            buf = packs[key]
            buf += b"\0" * ((-len(buf)) % 64)
            ofs.append((len(buf), len(blob)))
            buf += blob
        entries.append(struct.pack("<24s3h3hfHBB2I2I", name[:23].encode(),
                                   *[int(math.floor(v)) for v in mins], *[int(math.ceil(v)) for v in maxs],
                                   mass, 0, 0, SURF_WOOD, ofs[0][0], ofs[1][0], ofs[0][1], ofs[1][1]))
        pt = pspimage.convert(pattern_image(c1, c2, 64, 8, border=False), 64, False, max_levels=1)
        icons.append(pack_bytes(pt.clut + pt.levels[0]) if compress else pt.clut + pt.levels[0])
    with open(os.path.join(out_dir, "props_x.low.ppak"), "wb") as f:
        f.write(packs["low"])
    with open(os.path.join(out_dir, "props_x.ppak"), "wb") as f:
        f.write(packs["high"])
    with open(os.path.join(out_dir, "props_x.idx"), "wb") as f:
        f.write(struct.pack("<4sIII", b"PXIX", 1, len(entries), 1))
        f.write(struct.pack("<24s", b"HL2 Misc"))
        f.write(b"".join(entries))
    if compress:
        ofs = 16 + 8 * len(icons)
        table = bytearray()
        for blob in icons:
            table += struct.pack("<II", ofs, len(blob))
            ofs += len(blob)
        with open(os.path.join(out_dir, "props_x.icons"), "wb") as f:
            f.write(struct.pack("<4sIII", b"PXI2", len(icons), 0, 0) + table + b"".join(icons))
    else:
        with open(os.path.join(out_dir, "props_x.icons"), "wb") as f:
            f.write(struct.pack("<4sIII", b"PXIC", len(icons), 0, 0) + b"".join(icons))


# --- UI pack (fonts + icons) and map thumbnails ---------------------------------------------------

def write_ui(out_dir, font_regular, font_bold, compress=True):
    old = ui_mod._font_path
    ui_mod._font_path = lambda kind: font_bold if kind == "bold" else font_regular
    try:
        data = bytearray()

        def blob(b):
            nonlocal data
            data += b"\0" * ((-len(data)) % 16)
            o = len(data)
            data += b
            return o

        glyph_bytes = bytearray()
        font_recs = []
        for kind, size in ui_mod.FONTS:
            fw, fh, line, asc, atlas, glyphs = ui_mod.build_font(kind, size)
            font_recs.append((fw, fh, line, asc, blob(atlas), len(glyph_bytes)))
            for g in glyphs:
                glyph_bytes += struct.pack("<2H2B2bB3x", *g)

        images = []

        def add_image(name, img, max_w=64, max_h=64):
            canvas, iw, ih = ui_mod._fit_pow2(img, max_w, max_h)
            pt = pspimage.convert(canvas, max(canvas.width, canvas.height), False, max_levels=1)
            images.append((name, pt.width, pt.height, iw, ih, blob(pt.clut), blob(pt.levels[0])))

        for label, c1, c2 in (("Crate", (150, 105, 60, 255), (188, 140, 82, 255)),
                              ("Extra Barrel", (60, 90, 140, 255), (86, 124, 178, 255)),
                              ("Extra Block", (70, 130, 70, 255), (110, 170, 90, 255)),
                              ("weapon:hands", (200, 160, 130, 255), (170, 130, 100, 255)),
                              ("weapon:physgun", (50, 90, 200, 255), (90, 140, 240, 255)),
                              ("weapon:gravgun", (50, 90, 200, 255), (200, 130, 40, 255)),
                              ("weapon:toolgun", (200, 130, 40, 255), (90, 80, 70, 255)),
                              ("weapon:crowbar", (180, 60, 60, 255), (130, 40, 40, 255)),
                              ("weapon:pistol", (120, 120, 120, 255), (70, 70, 70, 255)),
                              ("weapon:357", (120, 120, 120, 255), (60, 60, 90, 255)),
                              ("weapon:smg", (100, 100, 100, 255), (50, 50, 50, 255)),
                              ("weapon:shotgun", (110, 90, 70, 255), (70, 60, 50, 255)),
                              ("weapon:ar2", (80, 90, 120, 255), (180, 120, 40, 255)),
                              ("weapon:crossbow", (120, 90, 60, 255), (80, 70, 60, 255)),
                              ("weapon:rpg", (90, 110, 70, 255), (60, 70, 50, 255)),
                              ("weapon:grenade", (90, 100, 80, 255), (50, 60, 50, 255)),
                              ("weapon:bugbait", (180, 150, 70, 255), (120, 100, 50, 255))):
            add_image("icon:" + label, pattern_image(c1, c2, 64, 8), 64, 64)
        logo = Image.new("RGBA", (256, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(logo)
        d.rounded_rectangle([0, 0, 255, 63], radius=10, fill=(26, 58, 138, 255), outline=(255, 255, 255, 255), width=2)
        d.rectangle([14, 22, 242, 42], fill=(255, 255, 255, 255))
        add_image("logo", logo, 256, 64)

        w = PmapWriter(ui_mod.PUI_MAGIC, ui_mod.PUI_VERSION)
        w.add("FNTS", bytes(16 * len(font_recs)), len(font_recs))
        w.add("GLYP", glyph_bytes, len(glyph_bytes) // 12)
        w.add("IMGS", bytes(64 * len(images)), len(images))
        w.add("DATA", data, len(data))
        base = w.section_offset("DATA")
        gbase = w.section_offset("GLYP")
        w.replace("FNTS", b"".join(struct.pack("<2H2BH2I", fw, fh, line, asc, 0, base + ao, gbase + go)
                                   for fw, fh, line, asc, ao, go in font_recs))
        w.replace("IMGS", b"".join(struct.pack("<48s4H2I", n.encode()[:47], tw, th, iw, ih, base + co, base + do)
                                   for n, tw, th, iw, ih, co, do in images))
        w.write(os.path.join(out_dir, "ui.pak"), compress=compress)
    finally:
        ui_mod._font_path = old


def write_thumbs(out_dir, map_names, compress=True):
    recs = []
    for i, name in enumerate(map_names):
        img = Image.new("RGBA", (128, 128), (30 + i * 20, 40, 80, 255))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 96, 127, 127], fill=(90, 120, 90, 255))
        d.rectangle([24, 28, 104, 100], fill=(180, 150, 110, 255), outline=(20, 20, 20, 255), width=2)
        pt = pspimage.convert(img, 128, False, max_levels=1)
        raw = pt.clut + pt.levels[0]
        recs.append((name, pack_bytes(raw) if compress else raw))
    with open(os.path.join(out_dir, "thumbs.pak"), "wb") as f:
        if compress:
            # PTH2: header, 40-byte records {map, offset, stored size}, packed/raw blobs
            f.write(struct.pack("<4sIII", b"PTH2", len(recs), 0, 0))
            ofs = 16 + 40 * len(recs)
            table = bytearray()
            for name, blob in recs:
                table += struct.pack("<32sII", name.encode("latin-1")[:31], ofs, len(blob))
                ofs += len(blob)
            f.write(table)
        else:
            # PTHB: the old layout, 36-byte records {map, offset} and fixed-size raw images
            f.write(struct.pack("<4sIII", b"PTHB", len(recs), 0, 0))
            ofs = 16 + 36 * len(recs)
            table = bytearray()
            for name, blob in recs:
                table += struct.pack("<32sI", name.encode("latin-1")[:31], ofs)
                ofs += len(blob)
            f.write(table)
        f.write(b"".join(blob for _n, blob in recs))


# --- Map (PMAP v7) ----------------------------------------------------------------------------------

def make_map(tier_id):
    half, height = ROOM_HALF, ROOM_HEIGHT

    # One patterned texture for the room
    tex_img = pattern_image((150, 150, 150, 255), (110, 110, 110, 255), 64, 16)
    pt = pspimage.convert(tex_img, 64, False, max_levels=1)
    txdt = pt.clut + pt.levels[0]

    # Six quads: floor, ceiling, four walls. u,v run 0..2 so the texture tiles.
    quads = [
        [(-half, -half, 0), (half, -half, 0), (half, half, 0), (-half, half, 0)],           # floor
        [(-half, -half, height), (half, -half, height), (half, half, height), (-half, half, height)],  # ceiling
        [(half, -half, 0), (half, half, 0), (half, half, height), (half, -half, height)],  # +x wall
        [(-half, -half, 0), (-half, half, 0), (-half, half, height), (-half, -half, height)],  # -x wall
        [(-half, half, 0), (half, half, 0), (half, half, height), (-half, half, height)],  # +y wall
        [(-half, -half, 0), (half, -half, 0), (half, -half, height), (-half, -half, height)],  # -y wall
    ]
    step = 1.0 / 16.0
    org = [-half, -half, 0.0]
    verts = bytearray()
    indices = bytearray()
    n = 0
    uv = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)]
    for quad in quads:
        for k, (x, y, z) in enumerate(quad):
            qu = int(round(uv[k][0] / 2.0 * 32768.0))
            qv = int(round(uv[k][1] / 2.0 * 32768.0))
            qx = int(round((x - org[0]) / step))
            qy = int(round((y - org[1]) / step))
            qz = int(round((z - org[2]) / step))
            verts += struct.pack("<HHIHhhh", qu, qv, 0xFF808080, qx, qy, qz, 0)
        indices += struct.pack("<6H", n, n + 1, n + 2, n, n + 2, n + 3)
        n += 4
    nverts, nidx = n, len(indices) // 2
    mins = [-half, -half, 0.0]
    maxs = [half, half, height]
    batch = struct.pack("<3I2H6f3f2f2f3I", 0, 0, nidx, 0, 4,  # flags NOCULL
                        *mins, *maxs, *org, 0.0, 0.0, 2.0, 2.0, int(step * 65536), 0, 0)

    # Collision: 6 axis-aligned boxes around the room (floor, ceiling, four walls)
    planes = []
    sides = []
    brushes = []

    def add_brush(mn, mx):
        first = len(sides)
        for nx, ny, nz, d in ((1, 0, 0, mx[0]), (-1, 0, 0, -mn[0]), (0, 1, 0, mx[1]), (0, -1, 0, -mn[1]),
                              (0, 0, 1, mx[2]), (0, 0, -1, -mn[2])):
            planes.append((float(nx), float(ny), float(nz), float(d)))
            sides.append(len(planes) - 1)
        brushes.append((first, 6, 1))

    add_brush((-half - 16, -half - 16, -16), (half + 16, half + 16, 0))             # floor
    add_brush((-half - 16, -half - 16, height), (half + 16, half + 16, height + 16))  # ceiling
    add_brush((-half - 16, -half - 16, -16), (-half, half + 16, height + 16))       # -x wall
    add_brush((half, -half - 16, -16), (half + 16, half + 16, height + 16))         # +x wall
    add_brush((-half - 16, -half - 16, -16), (half + 16, -half, height + 16))       # -y wall
    add_brush((-half - 16, half, -16), (half + 16, half + 16, height + 16))         # +y wall

    # BSP tree: leaf 0 is the air inside the room (no brushes). Each of the six planes splits off
    # one solid leaf holding the brush behind it: 1 floor, 2 ceiling, 3 -x, 4 +x, 5 -y, 6 +y.
    # Plane distance: inside when nx*x + ny*y + nz*z - dist <= 0; children[d >= 0] is taken first.
    def add_plane(nx, ny, nz, d):
        planes.append((float(nx), float(ny), float(nz), float(d)))
        return len(planes) - 1

    bounds = [(1, 0, 0, half, 4), (-1, 0, 0, half, 3), (0, 1, 0, half, 6),
              (0, -1, 0, half, 5), (0, 0, 1, height, 2), (0, 0, -1, 0.0, 1)]
    nodes = []
    for k, (nx, ny, nz, d, outside_leaf) in enumerate(bounds):
        pl = add_plane(nx, ny, nz, d)
        child0 = -1 - outside_leaf
        child1 = (k + 1) if k < len(bounds) - 1 else -1  # next node, or leaf 0 (air) at the end
        nodes.append(struct.pack("<3i", pl, child0, child1))
    leaves = struct.pack("<iIIIII", 0, 0, 0, 0, 0xFF606060, 0)
    for i in range(1, 7):
        leaves += struct.pack("<iIIIII", -1, 1, i - 1, 1, 0, 0)
    leaf_brushes = struct.pack(f"<{len(brushes)}I", *range(len(brushes)))

    # Visibility: one cluster, one batch, visible
    pvs_row_bytes = struct.pack("<I", 0x1)
    from bspconv.convert import code_rows
    pvsz = code_rows(pvs_row_bytes, 4, 1)

    sun = (0.4, 0.3, 0.866)
    sl = math.sqrt(sum(v * v for v in sun))
    sun = tuple(v / sl for v in sun)
    info = struct.pack("<4I2f6f2I3f2I5I", tier_id, 1, abgr(120, 160, 220), abgr(150, 170, 200),
                       512.0, 4000.0, -half - 16, -half - 16, -16, half + 16, half + 16, height + 16,
                       abgr(70, 110, 190), abgr(200, 215, 235), *sun, abgr(255, 245, 220), abgr(96, 96, 96),
                       0, 0, 0, 0, 0)

    w = PmapWriter()
    w.add("INFO", info, 1)
    w.add("SPWN", struct.pack("<4f", -128.0, 0.0, 8.0, 0.0), 1)
    w.add("TEXS", bytes(32), 1)
    w.add("TXDT", txdt, len(txdt))
    w.add("VERT", verts, nverts)
    w.add("INDX", indices, nidx)
    w.add("BTCH", batch, 1)
    w.add("PLAN", b"".join(struct.pack("<4f", *p) for p in planes), len(planes))
    w.add("NODE", b"".join(nodes), len(nodes))
    w.add("LEAF", leaves, 7)
    w.add("PVSZ", pvsz, 1)
    w.add("PVSM", struct.pack("<I", 0), 1)  # one batch, bit 0
    w.add("BRSH", b"".join(struct.pack("<3I", *b) for b in brushes), len(brushes))
    w.add("BSID", b"".join(struct.pack("<I", s) for s in sides), len(sides))
    w.add("LBRS", leaf_brushes, len(brushes))
    w.add("ENTS", b"", 0)
    w.add("EBAT", b"", 0)
    w.add("EBRL", b"", 0)
    w.add("EOUT", b"", 0)
    w.add("SPRP", b"", 0)
    w.add("SPVZ", b"", 0)
    w.add("PHYS", b"", 0)
    w.add("LSTY", b"", 0)
    w.add("LSTP", bytes(64), 64)
    w.add("SKYT", struct.pack("<i", -1), 1)
    base = w.section_offset("TXDT")
    w.replace("TEXS", struct.pack("<HHBBHI5I", pt.width, pt.height, 1, 0, 0, base,
                                  base + len(pt.clut), 0, 0, 0, 0))
    return writer_bytes(w, compress=False)  # write_data packs it if asked


def write_data(out_dir, font_regular, font_bold, tier="both", autoload=True, compress=True):
    os.makedirs(os.path.join(out_dir, "maps"), exist_ok=True)
    write_ui(out_dir, font_regular, font_bold, compress=compress)
    write_thumbs(out_dir, ["testroom"], compress=compress)
    write_core_props(out_dir, compress=compress)
    write_extras(out_dir, compress=compress)
    raw_full = make_map(1)
    raw_low = make_map(0)
    if tier in ("both", "high"):
        with open(os.path.join(out_dir, "maps", "testroom.pmap"), "wb") as f:
            f.write(pack_bytes(raw_full) if compress else raw_full)
    if tier in ("both", "low"):
        with open(os.path.join(out_dir, "maps", "testroom.low.pmap"), "wb") as f:
            f.write(pack_bytes(raw_low) if compress else raw_low)
    if autoload:
        lines = ["testroom -128 0 8 0 0", "lockinput",
                 "prop 0 20 0 60 0",        # core Crate
                 "prop 1 -40 40 60 0"]      # first extra prop (Extra Barrel; extras follow core models)
        with open(os.path.join(out_dir, "autoload.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out_dir")
    ap.add_argument("--font", default="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    ap.add_argument("--font-bold", default="")
    ap.add_argument("--tier", choices=["both", "low", "high"], default="both")
    ap.add_argument("--no-autoload", action="store_true")
    ap.add_argument("--raw", action="store_true", help="write the old uncompressed formats")
    args = ap.parse_args()
    if not os.path.isfile(args.font):
        sys.exit(f"font not found: {args.font} (pass --font)")
    bold = args.font_bold or args.font
    os.makedirs(args.out_dir, exist_ok=True)
    write_data(args.out_dir, args.font, bold, args.tier, not args.no_autoload, not args.raw)
    total = sum(os.path.getsize(os.path.join(r, n)) for r, _d, f in os.walk(args.out_dir) for n in f)
    print(f"wrote synthetic data to {args.out_dir}: {total / 1024:.0f} KB")


if __name__ == "__main__":
    main()
