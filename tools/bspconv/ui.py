"""UI pack (data/ui.pak): fonts, spawn icons, map thumbnails and the logo, for the PSP menus and HUD.

Layout, read by psp/src/ui.c (same sectioned container as .pmap):
  "FNTS": {u16 atlas_w, atlas_h; u8 line_height, ascent; u16 pad; u32 atlas_ofs; u32 glyph_ofs} per font
  "GLYP": {u16 x, y; u8 w, h; i8 xoff, yoff; u8 advance; u8 pad[3]} x 95 (ASCII 32..126) per font
  "IMGS": {char name[48]; u16 tex_w, tex_h; u16 w, h; u32 clut_ofs; u32 data_ofs} per image (T8, swizzled)
  "DATA": the atlases, CLUTs and image data. All offsets are absolute.
Font atlases are 8-bit coverage (T8 indexed into a white-with-alpha ramp built on the PSP).
"""

import io
import os
import struct

import numpy as np
from PIL import Image, ImageFont

from . import pspimage
from .pakpack import pack_bytes, size_change
from .pmap import PmapWriter
from .report import BuildReport, atomic_write
from .vpk import GameFS
from .vtf import Vtf

PUI_MAGIC = b"PUI "
PUI_VERSION = 1

# Tahoma is what GMod's Derma UI uses; DejaVu and Liberation are the Ubuntu fallbacks.
FONT_CANDIDATES = {
    "regular": ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"],
    "bold": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
             "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"],
}
# Order matters: psp/src/ui.h FONT_* indices
FONTS = [("regular", 11), ("bold", 12), ("bold", 18), ("bold", 26)]
# Decal textures (HL2's): name in the pack, material, size kept. game.c picks them by these names.
DECALS = [
    ("decal_blood1", "decals/blood1", 64), ("decal_blood2", "decals/blood2", 64),
    ("decal_blood3", "decals/blood3", 64), ("decal_blood4", "decals/flesh/blood1", 64),
    ("decal_concrete1", "decals/concrete/shot1", 32), ("decal_concrete2", "decals/concrete/shot2", 32),
    ("decal_metal1", "decals/metal/shot1", 32), ("decal_metal2", "decals/metal/shot2", 32),
    ("decal_wood1", "decals/wood/shot1", 32), ("decal_wood2", "decals/wood/shot2", 32),
    ("decal_glass1", "decals/glass/shot1", 32),
]
# The spawn menu's Weapons: game.c k_weapon_ids, with GMod's own weapon icons (its Weapons tab's)
WEAPON_ICONS = [
    ("hands", "weapon_fists"), ("physgun", "weapon_physgun"), ("gravgun", "weapon_physcannon"),
    ("toolgun", "gmod_tool"), ("crowbar", "weapon_crowbar"), ("pistol", "weapon_pistol"), ("357", "weapon_357"),
    ("smg", "weapon_smg1"), ("shotgun", "weapon_shotgun"), ("ar2", "weapon_ar2"), ("crossbow", "weapon_crossbow"),
    ("rpg", "weapon_rpg"), ("grenade", "weapon_frag"), ("bugbait", "weapon_bugbait"),
]


def _font_path(kind):
    for p in FONT_CANDIDATES[kind]:
        if os.path.exists(p):
            return p
    raise FileNotFoundError(f"no {kind} font found (install fonts-dejavu-core: sudo apt-get install fonts-dejavu-core)")


def _pow2(v):
    p = 16
    while p < v:
        p *= 2
    return p


def build_font(kind, size):
    font = ImageFont.truetype(_font_path(kind), size)
    ascent, descent = font.getmetrics()
    glyphs = []
    x = y = 0
    row_h = 0
    width = 256
    placed = []
    for code in range(32, 127):
        ch = chr(code)
        bbox = font.getbbox(ch)
        adv = int(round(font.getlength(ch)))
        if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
            placed.append((ch, None, 0, 0, 0, 0, adv))
            continue
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if x + w + 1 > width:
            x = 0
            y += row_h + 1
            row_h = 0
        placed.append((ch, bbox, x, y, w, h, adv))
        x += w + 1
        row_h = max(row_h, h)
    height = _pow2(y + row_h + 1)
    atlas = Image.new("L", (width, height), 0)
    for ch, bbox, gx, gy, w, h, adv in placed:
        if bbox is None:
            glyphs.append((0, 0, 0, 0, 0, 0, adv))
            continue
        g = Image.new("L", (w, h), 0)
        from PIL import ImageDraw
        ImageDraw.Draw(g).text((-bbox[0], -bbox[1]), ch, font=font, fill=255)
        atlas.paste(g, (gx, gy))
        glyphs.append((gx, gy, w, h, bbox[0], bbox[1], adv))
    data = pspimage.swizzle(np.array(atlas, dtype=np.uint8))
    return width, height, ascent + descent, ascent, data, glyphs


def _load_image(fs, path, sizes=None):
    data = fs.read(path)
    if data is None:
        return None
    if sizes is not None:
        sizes.append(len(data))
    if path.endswith(".vtf"):
        v = Vtf(data)
        return v.decode(0)
    return Image.open(io.BytesIO(data)).convert("RGBA")


def _fit_pow2(img, max_w, max_h):
    """Scales into max_w x max_h keeping aspect; returns (canvas RGBA pow2, content w, h)."""
    s = min(max_w / img.width, max_h / img.height, 1.0)
    w, h = max(1, int(img.width * s)), max(1, int(img.height * s))
    img = img.resize((w, h), Image.Resampling.LANCZOS)
    tw, th = _pow2(w), max(8, _pow2(h))
    canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    canvas.paste(img, (0, 0))
    return canvas, w, h


def build_ui(gmod_root, props, maps, out_path, log=print, thumb_files=None, report=None, cache=None):
    """props: (model path, label) for the spawn menu; maps: map names that may need thumbnails;
    thumb_files: {map name: a .png} for maps whose picture isn't in GMod's files (Workshop maps').
    A manifest is written beside ui.pak with the UI and thumbnail sizes."""
    fs = GameFS(gmod_root)
    source_sizes = []
    data = bytearray()

    def blob(b):
        nonlocal data
        data += b"\0" * ((-len(data)) % 16)
        o = len(data)
        data += b
        return o

    font_recs = []
    glyph_bytes = bytearray()
    for kind, size in FONTS:
        try:
            source_sizes.append(os.path.getsize(_font_path(kind)))
        except OSError:
            pass
        w, h, line, ascent, atlas, glyphs = build_font(kind, size)
        font_recs.append((w, h, line, ascent, blob(atlas), len(glyph_bytes)))
        for g in glyphs:
            glyph_bytes += struct.pack("<2H2B2bB3x", *g)

    images = []  # (name, tex_w, tex_h, w, h, clut_ofs, data_ofs)

    def add_image(name, img, max_w, max_h, alpha=True):
        canvas, w, h = _fit_pow2(img, max_w, max_h)
        pt = pspimage.convert(canvas, max(canvas.width, canvas.height), alpha, max_levels=1)
        images.append((name, pt.width, pt.height, w, h, blob(pt.clut), blob(pt.levels[0])))

    found = 0
    game_fs = {}
    for item in props:
        mdl, label = item[:2]
        game = item[2] if len(item) > 2 else ""
        try:
            if game:
                # A mounted game's model (npcs.txt game=): GMod's icon of that name could be HL2's model
                # (Half-Life: Source's models/barney.mdl), so draw it
                from .extras import render_icon
                from .materials import MaterialLoader
                from .npcbuild import game_dirs

                if game not in game_fs:
                    gfs = GameFS(gmod_root, game_dirs(game))
                    game_fs[game] = (gfs, MaterialLoader(gfs))
                img = render_icon(*game_fs[game], mdl, skin=item[3] if len(item) > 3 else 0, decimate="qem")
            else:
                img = _load_image(fs, "materials/spawnicons/" + mdl[:-4] + ".png", source_sizes)
        except Exception as exc:  # one bad model icon must not stop the whole UI pack
            log(f"  skip icon {mdl}: {type(exc).__name__}: {exc}")
            img = None
        if img is not None:
            add_image("icon:" + label, img, 64, 64)
            found += 1
    weapons = 0
    for wid, ent in WEAPON_ICONS:
        img = _load_image(fs, f"materials/entities/{ent}.png", source_sizes)
        if img is not None:
            add_image("icon:weapon:" + wid, img, 64, 64)
            weapons += 1
    # Map thumbnails go in a file of their own (thumbs.pak), read by the game only while they're
    # on screen: hundreds of maps' worth would take megabytes of RAM in this pack
    thumbs = []
    tf_fs = None
    for name in maps:
        # Half-Life's maps (hl1_<name>) look like Half-Life: Source's of the same name
        src = name[4:] if name.startswith("hl1_") else name
        img = _load_image(fs, f"maps/thumb/{name}.png", source_sizes) or _load_image(fs, f"maps/thumb/{src}.png", source_sizes)
        if img is None and thumb_files and name in thumb_files:
            try:
                source_sizes.append(os.path.getsize(thumb_files[name]))
            except OSError:
                pass
            img = Image.open(thumb_files[name]).convert("RGBA")
        if img is None:
            # Team Fortress 2's maps: the picture from its own map menu
            if tf_fs is None:
                from .steam import game_dir

                tf_fs = GameFS(gmod_root, [game_dir("Team Fortress 2/tf"), game_dir("Team Fortress 2/hl2")])
            img = _load_image(tf_fs, f"materials/vgui/maps/menu_thumb_{name}.vtf", source_sizes)
        if img is not None:
            sq = Image.new("RGBA", (128, 128), (0, 0, 0, 255))
            fit, w_, h_ = _fit_pow2(img.convert("RGBA"), 128, 128)
            sq.paste(fit.crop((0, 0, w_, h_)).resize((128, 128), Image.Resampling.LANCZOS), (0, 0))
            pt = pspimage.convert(sq, 128, False, max_levels=1)
            thumbs.append((name, pt.clut + pt.levels[0]))
    thumbs_path = os.path.join(os.path.dirname(out_path), "thumbs.pak")
    packed_thumbs = [(name, pack_bytes(data_)) for name, data_ in thumbs]
    thumbs_bytes = bytearray(struct.pack("<4sIII", b"PTH2", len(packed_thumbs), 0, 0))
    ofs = 16 + 40 * len(packed_thumbs)
    table = bytearray()
    for name, packed in packed_thumbs:
        table += struct.pack("<32sII", name.encode("latin-1")[:31], ofs, len(packed))
        ofs += len(packed)
    thumbs_bytes += table
    thumbs_bytes += b"".join(blob for _name, blob in packed_thumbs)
    # PTH2: header, then per thumbnail {char map[32]; u32 offset; u32 stored size}, then the blobs
    # (psp/src/ui.c). The older PTHB layout still loads.
    atomic_write(thumbs_path, bytes(thumbs_bytes))
    # The menus' logo: the game's own (brand.py), not another game's
    from .brand import draw_logo

    logo = draw_logo()
    add_image("logo", logo, 64, 64)
    # Blood splats and bullet holes. The game draws decals as "modulate" ones (surface x texture x 2, as
    # HL2's DecalModulate does), so each is laid on neutral grey first: grey leaves the wall as it is
    decals = 0
    for name, path, size in DECALS:
        img = _load_image(fs, f"materials/{path}.vtf", source_sizes)
        if img is None:
            continue
        flat = Image.new("RGBA", img.size, (128, 128, 128, 255))
        flat.alpha_composite(img.convert("RGBA"))
        add_image(name, flat.convert("RGB"), size, size, alpha=False)
        decals += 1
    log(f"  ui: {len(FONTS)} fonts, {found}/{len(props)} spawn icons, {weapons}/{len(WEAPON_ICONS)} weapon icons, "
        f"{len(thumbs)}/{len(maps)} map thumbnails (in {thumbs_path}), logo {'yes' if logo else 'no'}, {decals} decals")

    w = PmapWriter(PUI_MAGIC, PUI_VERSION)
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
    w.write(out_path)
    log(f"  wrote {out_path}: {size_change(w.raw_size, w.stored_size)}")
    own_report = report is None
    if own_report:
        report = BuildReport("ui", preset=None, output=out_path, command="ui")
    original = sum(source_sizes)
    converted = os.path.getsize(out_path) + os.path.getsize(thumbs_path)
    report.add(out_path, original_bytes=original, converted_bytes=converted, hash=None, warnings=[],
               output=out_path, fonts=len(FONTS), spawn_icons=found, weapon_icons=weapons,
               map_thumbnails=len(thumbs), decals=decals)
    if own_report:
        report.write()
        report.log_summary(log)
