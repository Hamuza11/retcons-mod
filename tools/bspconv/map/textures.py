"""Map material, texture and 2D skybox packing."""

import struct

import numpy as np
from PIL import Image

from .. import pspimage
from ..pmap import BATCH_ALPHATEST, BATCH_NOCULL, BATCH_TRANSLUCENT
from ..texture.importance import choose_texture_size, role_for_material


def _append_texture(txdt, tex_records, pt, flags):
    clut_ofs = len(txdt)
    txdt += pt.clut
    level_ofs = []
    for lvl in pt.levels:
        txdt += b"\0" * ((-len(txdt)) % 16)
        level_ofs.append(len(txdt))
        txdt += lvl
    txdt += b"\0" * ((-len(txdt)) % 16)
    tex_records.append((pt.width, pt.height, len(pt.levels), flags, clut_ofs, level_ofs))


def pack_map_textures(mats, mat_list, tier, bsp_path, log=print):
    """Packs map materials into TEXS records, TXDT bytes and batch flags."""
    tex_records = []
    txdt = bytearray()
    mat_flags = []
    missing = 0
    for mat, td in mat_list:
        keep_alpha = mat.alphatest or mat.translucent
        limit = choose_texture_size(role_for_material(mat.name or td.name, default="map"), tier["tex"])
        img = mats.load_texture(mat, limit, requester=bsp_path) if not mat.water else None
        if mat.water:
            # Water: the material's $fogcolor (e.g. "{38 52 46}") tinted see-through
            fc = mat.params.get("$fogcolor", "")
            nums = [float(x) for x in fc.replace("{", " ").replace("}", " ").replace("[", " ").replace("]", " ").split()
                    if x.replace(".", "", 1).isdigit()]
            if len(nums) >= 3:
                rgb = [v * 255 if max(nums[:3]) <= 1.0 else v for v in nums[:3]]
                rgb = [min(255, c * 1.6 + 30) for c in rgb]  # fog colours are dark; brighten for a surface
            else:
                rgb = [min(255, (c ** (1 / 2.2)) * 255) for c in td.reflectivity]
            pt = pspimage.solid(rgb, 150)
        elif img is None:
            missing += 1
            pt = pspimage.solid([min(255, (c ** (1 / 2.2)) * 255) for c in td.reflectivity])
        else:
            pt = pspimage.convert(img, limit, keep_alpha)
        flags = 0
        if mat.alphatest:
            flags |= BATCH_ALPHATEST
        if mat.translucent or mat.water:
            flags |= BATCH_TRANSLUCENT
        if mat.nocull or mat.water:  # water is also seen from underneath
            flags |= BATCH_NOCULL
        mat_flags.append(flags)
        _append_texture(txdt, tex_records, pt, flags)
    log(f"  textures: {len(tex_records)} ({missing} missing, flat colour used), {len(txdt) / 1024:.0f} KB")
    return tex_records, txdt, mat_flags, missing


def pack_skybox(mats, ents, bsp_path, tier, log, tex_records, txdt):
    """Appends the six 2D skybox faces and returns (sky_first, sky_horizon)."""
    # 2D skybox: six faces in Quake/Source order rt bk lf ft up dn, appended after the map's textures.
    # GMod's "painted" sky is drawn from env_skypaint colours instead.
    sky_first = -1
    sky_horizon = None  # average colour just above the horizon, used for fog so distant walls blend in
    skyname = (ents[0].get("skyname", "") if ents else "").lower()
    if skyname and skyname != "painted":
        faces_img = []
        for suffix in ("rt", "bk", "lf", "ft", "up", "dn"):
            mat = mats.get(f"skybox/{skyname}{suffix}", requester=bsp_path)
            img = mats.load_texture(mat, tier["sky"], requester=bsp_path)
            if img is None and suffix == "dn" and faces_img:
                # Many skies skip the bottom face: fill it with the sides' lowest colour
                low = np.array(faces_img[0].convert("RGB"))[-4:].reshape(-1, 3).mean(axis=0)
                img = Image.new("RGBA", (64, 64), tuple(int(c) for c in low) + (255,))
            if img is None:
                faces_img = None
                break
            faces_img.append(img)
        if faces_img:
            band = [np.array(f.convert("RGB").resize((32, 32)))[14:20].reshape(-1, 3) for f in faces_img[:4]]
            sky_horizon = tuple(float(c) / 255.0 for c in np.concatenate(band).mean(axis=0))
            sky_first = len(tex_records)
            for img in faces_img:
                pt = pspimage.convert(img.convert("RGB").convert("RGBA"), tier["sky"], False, max_levels=2)
                _append_texture(txdt, tex_records, pt, 0)
            log(f"  skybox: {skyname}")
        else:
            log(f"  skybox: {skyname} not found, using a gradient")
    return sky_first, sky_horizon


def tex_record_data(writer, tex_records):
    """Builds the TEXS table with absolute TXDT offsets for the finished PMAP writer."""
    base = writer.section_offset("TXDT")
    tex_data = bytearray()
    for width, height, levels, flags, clut_ofs, level_ofs in tex_records:
        lv = [base + o for o in level_ofs] + [0] * (5 - len(level_ofs))
        tex_data += struct.pack("<HHBBHI5I", width, height, levels, flags, 0, base + clut_ofs, *lv)
    return bytes(tex_data)
