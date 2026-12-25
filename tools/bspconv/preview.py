"""Contact-sheet preview for converted first-person view models.

The preview loads the same converted weapon and arm meshes as the packers, poses them in
the merged weapon skeleton's idle, draw, fire and reload sequences, and draws the four
frames into one PNG. It uses a small software triangle rasterizer (numpy + Pillow) so it
needs no GPU, window or PSP runtime. Missing actions become labelled placeholder tiles.

Public API:
    render_frame(source, width=256, height=None, camera=None, materials=None, textures=None)
    render_contact_sheet(frames, out_path, size=256, cols=4, labels=None, ...)
    preview_viewmodel(fs, weapon_path, arms_path, out_path, tier="low", skin=0, size=256)
    main(argv=None)   # CLI: bspconv preview <model> --arms ... -o sheet.png
"""

import argparse
import colorsys
import hashlib
import io
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .animation import AnimDesc, Skeleton, mat_mul
from .models import StudioModel
from .report import atomic_write
from .viewmodel import (
    ViewmodelError,
    hand_profile,
    load_arms_only,
    load_viewmodel_parts,
)
from .viewmodel.hands import _pose_arms_into, _pose_weapon_into, _world_matrices
from .vpk import GameFS

PREVIEW_LABELS = ("idle", "draw", "fire", "reload")
PREVIEW_ACTS = {
    "idle": ("ACT_VM_IDLE", "ACT_VM_IDLE_LOWERED"),
    "draw": ("ACT_VM_DRAW",),
    "fire": ("ACT_VM_PRIMARYATTACK", "ACT_VM_MISSCENTER", "ACT_VM_THROW", "ACT_VM_ATTACK"),
    "reload": ("ACT_VM_RELOAD", "ACT_SHOTGUN_RELOAD_START"),
}
DEFAULT_ARMS = "models/weapons/c_arms_citizen.mdl"
BACKGROUND = (20, 24, 30)
LIGHT_DIR = (0.32, -0.42, 0.85)


# --- Small vector helpers -------------------------------------------------------------------------

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _normalize(v):
    n = math.sqrt(_dot(v, v))
    return (v[0] / n, v[1] / n, v[2] / n) if n > 1e-12 else (0.0, 0.0, 1.0)


# --- Materials and colours ------------------------------------------------------------------------

def _rgb_tuple(value):
    """Turns (r, g, b) or '#rrggbb' into an RGB tuple in 0..255."""
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if len(s) == 3:
            s = "".join(c * 2 for c in s)
        if len(s) >= 6:
            try:
                return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                pass
        return None
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        vals = [float(v) for v in value[:3]]
        if max(vals) <= 1.0:
            vals = [v * 255.0 for v in vals]
        return tuple(max(0.0, min(255.0, v)) for v in vals)
    return None


def _material_color(material, materials=None):
    """Stable visible colour for a material name, or an override from `materials`."""
    name = str(material or "").lower()
    override = None
    if materials and material in materials:
        override = (materials[material], material)
    elif materials:
        for key, value in materials.items():
            if str(key).lower() == name:
                override = (value, key)
                break
    if override is not None:
        rgb = _rgb_tuple(override[0])
        if rgb is not None:
            return rgb
    if "sleeve" in name:
        return (72, 94, 128)
    if "skin" in name or "flesh" in name or "hand" in name:
        return (228, 174, 138)
    if "weapon" in name or "body" in name:
        return (112, 126, 146)
    digest = hashlib.md5(name.encode("utf-8", "replace")).digest()
    hue = digest[0] / 255.0
    sat = 0.35 + digest[1] / 255.0 * 0.25
    val = 0.62 + digest[2] / 255.0 * 0.22
    r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
    return (r * 255.0, g * 255.0, b * 255.0)


def _texture_array(textures, material, materials=None):
    source = None
    if textures and material in textures:
        source = textures[material]
    elif materials and material in materials:
        source = materials[material]
    if isinstance(source, Image.Image):
        return np.asarray(source.convert("RGB"), dtype=np.float32)
    if isinstance(source, np.ndarray) and source.ndim == 3 and source.shape[2] >= 3:
        return source[:, :, :3].astype(np.float32)
    return None


def _vertex_rgb(mesh, index, fallback):
    colors = getattr(mesh, "colors", None)
    if colors is not None and index < len(colors):
        rgb = _rgb_tuple(colors[index])
        if rgb is not None:
            return rgb
    return fallback


# --- Posed mesh handling --------------------------------------------------------------------------

def _iter_meshes(source):
    if source is None:
        return []
    if isinstance(source, dict):
        source = source.get("model", source.get("meshes"))
        if source is None:
            return []
    meshes = getattr(source, "meshes", None)
    if meshes is None and isinstance(source, (list, tuple)):
        meshes = source
    return list(meshes or [])


def _iter_positions(source):
    for mesh in _iter_meshes(source):
        for v in mesh.verts:
            if len(v) >= 8:
                yield (float(v[5]), float(v[6]), float(v[7]))


def _bounds_of(sources):
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for source in sources:
        for p in _iter_positions(source):
            for k in range(3):
                lo[k] = min(lo[k], p[k])
                hi[k] = max(hi[k], p[k])
    if lo[0] is math.inf:
        return None
    return tuple(lo), tuple(hi)


def make_camera(bounds, width, height, fov=38.0, direction=None, margin=1.08):
    """Builds a perspective camera that frames an axis-aligned bounds box.

    `direction` is the vector from the target point to the camera (default: slightly
    left, below and above a side-on view, so a weapon's length and both hands are clear).
    """
    lo, hi = bounds
    center = tuple((lo[k] + hi[k]) * 0.5 for k in range(3))
    diagonal = math.sqrt(sum((hi[k] - lo[k]) ** 2 for k in range(3)))
    radius = max(diagonal * 0.5, 1e-3)
    aspect = max(width, 1) / max(height, 1)
    half_v = math.radians(fov) * 0.5
    half_h = math.atan(math.tan(half_v) * aspect)
    half = max(1e-3, min(half_v, half_h))
    dist = radius / math.sin(half) * margin
    d = _normalize(direction if direction is not None else (-0.22, -1.0, 0.28))
    pos = tuple(center[k] + d[k] * dist for k in range(3))
    forward = tuple(-d[k] for k in range(3))
    right = _normalize(_cross(forward, (0.0, 0.0, 1.0)))
    up = _cross(right, forward)
    focal = 0.5 * height / math.tan(half_v)
    return {"pos": pos, "right": right, "up": up, "forward": forward, "focal": focal,
            "width": width, "height": height, "center": center, "radius": radius}


# --- Software rasterizer --------------------------------------------------------------------------

def _clip_near(poly, near):
    """Clips a convex polygon in camera space against depth >= near."""
    out = []
    n = len(poly)
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        da = a[2] - near
        db = b[2] - near
        if da >= 0.0:
            out.append(a)
        if (da < 0.0 < db) or (db < 0.0 < da):
            t = da / (da - db)
            out.append(tuple(a[k] + (b[k] - a[k]) * t for k in range(len(a))))
    return out


def _raster_triangle(zbuf, canvas, tri, shade, texture, material_rgb, width, height):
    p0, p1, p2 = tri
    x0, y0 = p0[0], p0[1]
    x1, y1 = p1[0], p1[1]
    x2, y2 = p2[0], p2[1]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    if abs(area) < 1e-9:
        return
    minx = max(0, int(math.floor(min(x0, x1, x2))))
    maxx = min(width - 1, int(math.ceil(max(x0, x1, x2))))
    miny = max(0, int(math.floor(min(y0, y1, y2))))
    maxy = min(height - 1, int(math.ceil(max(y0, y1, y2))))
    if minx > maxx or miny > maxy:
        return
    xs = np.arange(minx, maxx + 1, dtype=np.float32) + 0.5
    ys = np.arange(miny, maxy + 1, dtype=np.float32) + 0.5
    X, Y = np.meshgrid(xs, ys)
    inv_area = 1.0 / area
    w0 = ((x1 - X) * (y2 - Y) - (x2 - X) * (y1 - Y)) * inv_area
    w1 = ((x2 - X) * (y0 - Y) - (x0 - X) * (y2 - Y)) * inv_area
    w2 = 1.0 - w0 - w1
    inside = (w0 >= -1e-5) & (w1 >= -1e-5) & (w2 >= -1e-5)
    if not inside.any():
        return
    z0, z1, z2 = max(p0[2], 1e-4), max(p1[2], 1e-4), max(p2[2], 1e-4)
    invz = w0 / z0 + w1 / z1 + w2 / z2
    depth = 1.0 / np.maximum(invz, 1e-9)
    zwin = zbuf[miny:maxy + 1, minx:maxx + 1]
    mask = inside & (depth < zwin)
    if not mask.any():
        return
    zmask = mask
    if texture is not None:
        a0 = (w0[zmask] / z0) / invz[zmask]
        a1 = (w1[zmask] / z1) / invz[zmask]
        a2 = (w2[zmask] / z2) / invz[zmask]
        u = a0 * p0[3] + a1 * p1[3] + a2 * p2[3]
        v = a0 * p0[4] + a1 * p1[4] + a2 * p2[4]
        th, tw = texture.shape[:2]
        ux = np.floor((u % 1.0) * tw).astype(np.int32) % tw
        vy = np.floor((v % 1.0) * th).astype(np.int32) % th
        rgb = texture[vy, ux] * shade
    else:
        a0 = (w0[zmask] / z0) / invz[zmask]
        a1 = (w1[zmask] / z1) / invz[zmask]
        a2 = (w2[zmask] / z2) / invz[zmask]
        rgb = (a0[:, None] * np.asarray(p0[5:8], np.float32)
               + a1[:, None] * np.asarray(p1[5:8], np.float32)
               + a2[:, None] * np.asarray(p2[5:8], np.float32)) * shade
    zwin[zmask] = depth[zmask]
    win = canvas[miny:maxy + 1, minx:maxx + 1]
    win[zmask] = np.clip(rgb + 0.5, 0, 255).astype(np.uint8)


def render_frame(source, width=256, height=None, camera=None, materials=None, textures=None,
                 background=BACKGROUND, fov=38.0, direction=None):
    """Renders one posed model (or mesh list) with a z-buffered flat/material rasterizer."""
    width = int(width)
    height = int(height if height is not None else width)
    width, height = max(1, width), max(1, height)
    meshes = _iter_meshes(source)
    if camera is None:
        bounds = _bounds_of([source]) or ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
        camera = make_camera(bounds, width, height, fov=fov, direction=direction)
    canvas = np.empty((height, width, 3), dtype=np.uint8)
    canvas[:, :] = background
    zbuf = np.full((height, width), np.inf, dtype=np.float32)
    light = _normalize(LIGHT_DIR)
    cam_pos = camera["pos"]
    right, up, forward = camera["right"], camera["up"], camera["forward"]
    focal = camera["focal"]
    cx, cy = width * 0.5, height * 0.5

    for mesh in meshes:
        material = getattr(mesh, "material", "")
        material_rgb = _material_color(material, materials)
        texture = _texture_array(textures, material, materials)
        verts = mesh.verts
        for tri in mesh.tris:
            if len(tri) < 3:
                continue
            try:
                a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
                va, vb, vc = verts[a], verts[b], verts[c]
            except (IndexError, TypeError, ValueError):
                continue
            if len(va) < 8 or len(vb) < 8 or len(vc) < 8:
                continue
            pa, pb, pc = (va[5], va[6], va[7]), (vb[5], vb[6], vb[7]), (vc[5], vc[6], vc[7])
            normal = _cross(_sub(pb, pa), _sub(pc, pa))
            if _dot(normal, normal) < 1e-14:
                continue
            normal = _normalize(normal)
            shade = 0.42 + 0.58 * abs(_dot(normal, light))
            poly = []
            for idx, v, p in ((a, va, pa), (b, vb, pb), (c, vc, pc)):
                d = _sub(p, cam_pos)
                color = _vertex_rgb(mesh, idx, material_rgb)
                poly.append((_dot(d, right), _dot(d, up), _dot(d, forward),
                             float(v[0]), float(v[1]), float(color[0]), float(color[1]), float(color[2])))
            poly = _clip_near(poly, 0.02)
            if len(poly) < 3:
                continue
            screen = []
            for p in poly:
                depth = max(p[2], 1e-4)
                screen.append((cx + p[0] * focal / depth, cy - p[1] * focal / depth,
                               depth, p[3], p[4], p[5], p[6], p[7]))
            for i in range(1, len(screen) - 1):
                _raster_triangle(zbuf, canvas, (screen[0], screen[i], screen[i + 1]),
                                 shade, texture, material_rgb, width, height)
    return Image.fromarray(canvas, "RGB")


# --- Contact sheet --------------------------------------------------------------------------------

def _tile_size(size):
    if isinstance(size, (tuple, list)):
        return max(1, int(size[0])), max(1, int(size[1]))
    return max(1, int(size)), max(1, int(size))


def _font(px):
    try:
        return ImageFont.load_default(size=max(9, int(px)))
    except (TypeError, ValueError):
        return ImageFont.load_default()


def _draw_text(draw, xy, text, fill, px, anchor="la"):
    try:
        draw.text(xy, text, fill=fill, font=_font(px), anchor=anchor)
    except (TypeError, ValueError):
        draw.text(xy, text, fill=fill)


def _placeholder_tile(width, height, text):
    img = Image.new("RGB", (width, height), (28, 33, 42))
    draw = ImageDraw.Draw(img)
    step = max(16, min(width, height) // 8)
    for x in range(0, width, step):
        draw.line((x, 0, x, height), fill=(38, 44, 55), width=1)
    for y in range(0, height, step):
        draw.line((0, y, width, y), fill=(38, 44, 55), width=1)
    draw.line((0, 0, width, height), fill=(66, 48, 48), width=1)
    draw.line((width, 0, 0, height), fill=(66, 48, 48), width=1)
    draw.rectangle((1, 1, width - 2, height - 2), outline=(104, 80, 80), width=1)
    _draw_text(draw, (width / 2, height / 2 - max(9, height // 20)),
               "?", (210, 150, 150), max(14, height // 5), "mm")
    _draw_text(draw, (width / 2, height / 2 + max(12, height // 5)),
               text, (190, 190, 200), max(10, height // 16), "mm")
    return img


def _label_tile(tile, label, missing=False):
    tile = tile.convert("RGB")
    draw = ImageDraw.Draw(tile)
    px = max(9, tile.height // 14)
    band = px + 8
    fill = (50, 26, 26) if missing else (12, 15, 20)
    draw.rectangle((0, 0, tile.width, band), fill=fill)
    text = str(label)
    if missing and "missing" not in text.lower():
        text = f"{text} (missing)"
    _draw_text(draw, (6, band / 2), text, (245, 245, 245), px, "lm")
    return tile


def _frame_is_placeholder(frame):
    return frame is None or (isinstance(frame, dict) and bool(frame.get("placeholder")))


def _frame_model(frame):
    if frame is None or isinstance(frame, (Image.Image, np.ndarray)):
        return None
    if isinstance(frame, dict):
        if frame.get("placeholder"):
            return None
        return frame.get("model", frame.get("meshes"))
    return frame


def _frame_label(frame, index, labels):
    if labels is not None and index < len(labels):
        return labels[index]
    if isinstance(frame, dict) and frame.get("label"):
        return str(frame["label"])
    return f"frame {index + 1}"


def render_contact_sheet(frames, out_path, size=256, cols=4, labels=None, materials=None,
                         textures=None, background=BACKGROUND, fov=38.0, direction=None):
    """Draws frames (PIL images, arrays, posed models or placeholder markers) into one PNG.

    Each tile is `size` pixels square (or `(width, height)`). Model frames share one camera
    framed on the union of their bounds, so poses are directly comparable. Placeholder
    frames are drawn as labelled tiles. Returns metadata about the sheet.
    """
    frames = list(frames or [])
    tile_w, tile_h = _tile_size(size)
    cols = max(1, int(cols))
    if not frames:
        frames = [{"placeholder": True, "label": "no frames", "placeholder_text": "no frames"}]
    labels = [_frame_label(frame, i, labels) for i, frame in enumerate(frames)]
    model_frames = [_frame_model(f) for f in frames]
    camera = None
    bounds = _bounds_of([m for m in model_frames if m is not None])
    if bounds is not None:
        camera = make_camera(bounds, tile_w, tile_h, fov=fov, direction=direction)

    tiles, placeholders = [], []
    for frame, label, model in zip(frames, labels, model_frames):
        if _frame_is_placeholder(frame):
            reason = ""
            if isinstance(frame, dict):
                reason = frame.get("reason") or frame.get("placeholder_text") or ""
            text = reason if reason else f"missing: {label}"
            if "missing" not in text.lower() and "no " not in text.lower():
                text = f"missing: {text}"
            tile = _placeholder_tile(tile_w, tile_h, text)
            missing = True
        elif model is not None:
            tile = render_frame(model, tile_w, tile_h, camera=camera, materials=materials,
                                textures=textures, background=background)
            missing = False
        elif isinstance(frame, Image.Image):
            tile = frame.convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
            missing = False
        elif isinstance(frame, np.ndarray):
            tile = Image.fromarray(frame.astype(np.uint8), "RGB").resize(
                (tile_w, tile_h), Image.Resampling.LANCZOS)
            missing = False
        else:
            tile = _placeholder_tile(tile_w, tile_h, f"unreadable: {label}")
            missing = True
        tiles.append(_label_tile(tile, label, missing=missing))
        placeholders.append(missing)

    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tile_w, rows * tile_h), background)
    for i, tile in enumerate(tiles):
        sheet.paste(tile, ((i % cols) * tile_w, (i // cols) * tile_h))
    buf = io.BytesIO()
    sheet.save(buf, format="PNG")
    atomic_write(out_path, buf.getvalue())
    return {
        "path": out_path,
        "width": sheet.width,
        "height": sheet.height,
        "tile_width": tile_w,
        "tile_height": tile_h,
        "cols": cols,
        "labels": labels,
        "placeholders": placeholders,
    }


# --- View-model preview ---------------------------------------------------------------------------

def _find_action(sk, kind):
    """(file index, AnimDesc, loop) for an action, skipping delta/gesture sequences."""
    activities = PREVIEW_ACTS[kind]
    for want in activities:
        for fi, f in enumerate(sk.files):
            for label, act, anim, flags in f.sequences():
                if act.upper() == want and 0 <= anim < f.num_anims:
                    desc = AnimDesc(f, anim)
                    if desc.flags & 0x0004:
                        continue
                    return fi, desc, bool(flags & 1)
    if kind == "idle":
        for fi, f in enumerate(sk.files):
            for label, _act, anim, flags in f.sequences():
                if "idle" in label.lower() and 0 <= anim < f.num_anims:
                    desc = AnimDesc(f, anim)
                    if desc.flags & 0x0004:
                        continue
                    return fi, desc, bool(flags & 1)
    return None


def _frame_index(kind, desc):
    frames = max(1, int(getattr(desc, "num_frames", 1) or 1))
    if kind == "idle" or frames <= 1:
        return 0.0
    return (frames - 1) * 0.5


def _tier_setup(tier):
    from .config import PRESETS, normalize_preset

    try:
        key = normalize_preset(tier)
    except ValueError:
        raise ValueError(f"unknown preview tier {tier!r} (use ultra-low, low, balanced or high)") from None
    row = PRESETS[key]["viewmodel"]
    return row["max_tris"], row["root_lod"], row["weapon_tris"], row["arms_tris"]


def preview_viewmodel(fs, weapon_path, arms_path, out_path, tier="low", skin=0, size=256, log=print):
    """Loads the converted view model and renders idle/draw/fire/reload to one PNG.

    Missing animations become labelled placeholder tiles instead of an error. `arms_path=None`
    or "" previews a standalone weapon. Returns a metadata dictionary (also useful in build
    reports): path, labels, missing, present, triangles, LODs, hand profile and frame sizes.
    """
    total_budget, root_lod, weapon_budget, arms_budget = _tier_setup(tier)
    arms_path = arms_path or ""
    weapon, arms = load_viewmodel_parts(fs, weapon_path, arms_path, total_budget, skin=skin,
                                        root_lod=root_lod, weapon_tris=weapon_budget,
                                        arms_tris=arms_budget)
    arms_only = None
    if weapon is None:
        if not arms_path:
            raise ViewmodelError(f"{weapon_path}: model not found or has no valid LOD")
        arms_only = load_arms_only(fs, weapon_path, arms_path, arms_budget)
        if arms_only is None:
            raise ViewmodelError(f"{weapon_path}: model not found or has no valid LOD")
    if weapon is not None and arms_path and arms is None:
        raise ViewmodelError(f"{arms_path}: arms model is not readable or has no valid hand LOD")
    active_arms = arms if arms is not None else arms_only
    posed_mdl = weapon_path if weapon is not None else arms_path
    try:
        sk = Skeleton(fs, weapon_path)
    except (ValueError, IndexError, KeyError) as exc:
        raise ViewmodelError(f"{weapon_path}: cannot read animation skeleton: {exc}") from exc

    frame_specs = []
    missing, present = [], []
    frame_triangles = {}
    require_hands = bool(getattr(active_arms, "arm_rig", {}).get("has_fingers", False))
    for kind in PREVIEW_LABELS:
        found = _find_action(sk, kind)
        if found is None:
            missing.append(kind)
            frame_triangles[kind] = 0
            frame_specs.append({"placeholder": True, "label": kind,
                                "reason": f"missing animation: {kind}"})
            continue
        fi, desc, _loop = found
        try:
            pose = sk.local_pose(fi, desc, _frame_index(kind, desc))
            world = _world_matrices(sk, pose)
            posed = StudioModel(posed_mdl)
            posed.lod = getattr(weapon, "lod", 0) if weapon is not None else getattr(active_arms, "lod", 0)
            posed.surfaceprop = getattr(weapon, "surfaceprop", None) if weapon is not None else "flesh"
            posed.mass = getattr(weapon, "mass", 1.0) if weapon is not None else 1.0
            if weapon is not None:
                skin_m = [mat_mul(world[b], sk.bones[b].pose_to_bone) for b in range(len(sk.bones))]
                _pose_weapon_into(posed, weapon, skin_m)
            if active_arms is not None:
                _pose_arms_into(posed, active_arms, world, arms_path, require_hands)
            posed.tris = sum(len(m.tris) for m in posed.meshes)
        except (ValueError, IndexError, KeyError) as exc:
            missing.append(kind)
            frame_triangles[kind] = 0
            frame_specs.append({"placeholder": True, "label": kind,
                                "reason": f"pose failed: {exc}"})
            continue
        present.append(kind)
        frame_triangles[kind] = posed.tris
        frame_specs.append({"model": posed, "label": kind})

    sheet = render_contact_sheet(frame_specs, out_path, size=size, cols=4,
                                 labels=list(PREVIEW_LABELS))
    weapon_tris = sum(len(m.tris) for m in weapon.meshes) if weapon is not None else 0
    arms_tris = sum(len(m.tris) for m in active_arms.meshes) if active_arms is not None else 0
    prof = getattr(active_arms, "hand_profile", None)
    if prof is None and active_arms is not None and getattr(active_arms, "arm_rig", None):
        prof = hand_profile(active_arms, active_arms.arm_rig)
    meta = {
        "path": out_path,
        "labels": list(PREVIEW_LABELS),
        "present": present,
        "missing": missing,
        "placeholders": sheet["placeholders"],
        "tier": tier,
        "skin": int(skin),
        "weapon_lod": getattr(weapon, "lod", None) if weapon is not None else None,
        "arms_lod": getattr(active_arms, "arms_lod", None) if active_arms is not None else None,
        "triangles": weapon_tris + arms_tris,
        "weapon_tris": weapon_tris,
        "arms_tris": arms_tris,
        "hand_profile": prof,
        "bones": len(sk.bones),
        "frame_triangles": frame_triangles,
        "width": sheet["width"],
        "height": sheet["height"],
        "tile_width": sheet["tile_width"],
        "tile_height": sheet["tile_height"],
    }
    if log:
        log(f"  preview [{tier}] {weapon_path}: {meta['triangles']} tris, "
            f"present {', '.join(present) if present else 'none'}"
            + (f", missing {', '.join(missing)}" if missing else "")
            + f" -> {out_path}")
    return meta


# --- CLI ------------------------------------------------------------------------------------------

def _fs_from_steam(gmod=None):
    if gmod:
        root = gmod
    else:
        from . import steam

        root = steam.gmod_dir()
        if root:
            root = steam.normalize_gmod(root)
    if not root or not os.path.isdir(os.path.join(root, "garrysmod")):
        raise ValueError("GarrysMod not found; pass --gmod /path/to/GarrysMod")
    return GameFS(root)


def main(argv=None):
    p = argparse.ArgumentParser(prog="bspconv preview",
                                description="Render idle/draw/fire/reload contact sheet for a first-person model")
    p.add_argument("model", help="weapon model path inside GMod, e.g. models/weapons/v_pistol.mdl")
    p.add_argument("--arms", default=DEFAULT_ARMS, help="arms model path (default: %(default)s)")
    p.add_argument("--no-arms", action="store_true", help="preview the weapon without arms")
    p.add_argument("-o", "--out", default="viewmodel_preview.png", help="output PNG path")
    p.add_argument("--tier", choices=["ultra-low", "low", "balanced", "high"], default="low")
    p.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                   help="quality preset (overrides --tier)")
    p.add_argument("--skin", type=int, default=0, help="skin family (default 0)")
    p.add_argument("--size", type=int, default=256, help="tile size in pixels (default 256)")
    p.add_argument("--gmod", default=None, help="GarrysMod install folder (default: auto-detect)")
    args = p.parse_args(argv)
    try:
        fs = _fs_from_steam(args.gmod)
        meta = preview_viewmodel(fs, args.model, "" if args.no_arms else args.arms,
                                 args.out, tier=args.preset or args.tier, skin=args.skin, size=args.size)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{meta['path']}: {meta['width']}x{meta['height']}, "
          f"{len(meta['present'])}/4 poses, {meta['triangles']} tris")
    for label in meta["missing"]:
        print(f"  missing animation: {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
