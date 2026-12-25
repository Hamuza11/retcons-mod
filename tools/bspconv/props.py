"""Builds the prop pack (.ppak): the spawnable models, with textures and physics boxes.

Layout matches psp/src/ppak_format.h. It uses the same sectioned container as .pmap.
"""

import os
import struct

from .cache import model_source_info
from .config import PRESETS, normalize_preset, prop_tiers
from . import pspimage
from .materials import MaterialLoader
from .texture.importance import choose_texture_size, role_for_material
from .models import load_model, pose_in_sequence
from .viewmodels import load_arms_only, load_viewmodel, viewmodel_arms_budget
from .phy import align_to_mesh, hull_planes, read_convex_pieces, simplify
from .pakpack import size_change
from .pmap import BATCH_ALPHATEST, BATCH_TRANSLUCENT, PmapWriter
from .report import BuildReport, manifest_path
from .vpk import GameFS

PPAK_MAGIC = b"PPAK"
PPAK_VERSION = 1

# Presets come from config.py; each row has tex/max_tris/root_lod and per-role overrides.
TIERS = prop_tiers()

# Vehicles and view models have more separate parts than ordinary props. In low detail they use LOD 1
# and a larger budget so wheels, hands and moving parts keep their shape.
LOW_VEHICLE_MAX_TRIS = 600
LOW_VEHICLE_ROOT_LOD = 1


SHAPES = {"box": 0, "sphere": 1, "cylinder": 2, "hull": 3}
SHAPE_AUTO = -1  # convex hulls from the model's .phy when it has one, else a box
MODEL_HIDDEN = 0x100
MODEL_CREATOR = 0x1000  # mapped to the toolgun's Creator mode (first one in the pack)
HULL_MAX_PIECES = 16
HULL_PIECE_POINTS = 20  # points per piece before building its planes
HULL_SAMPLE_POINTS = 32  # contact sample points per model

# Impact-sound class from the model's physics surfaceprop (psp/src/ppak_format.h SURF_*)
SURFACES = [("wood", 1), ("metal", 2), ("popcan", 2), ("plastic", 3), ("concrete", 4), ("rock", 4), ("brick", 4),
            ("tile", 4),
            ("glass", 5), ("cardboard", 6), ("paper", 6), ("flesh", 7), ("watermelon", 7), ("rubber", 8),
            ("tire", 8), ("computer", 3), ("pottery", 4), ("ceramic", 4)]


def read_prop_list(path):
    """Lines: model path | display name | options. Returns (path, label, shape, flags)."""
    out = []
    with open(path) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            cols = [c.strip() for c in line.split("|")]
            mdl = cols[0].lower()
            label = cols[1] if len(cols) > 1 and cols[1] else os.path.splitext(os.path.basename(mdl))[0]
            shape, flags, skin = SHAPE_AUTO, 0, 0
            for opt in (cols[2].split() if len(cols) > 2 else []):
                if opt.startswith("shape="):
                    shape = SHAPES.get(opt[6:], 0)
                elif opt.startswith("skin="):
                    skin = int(opt[5:])
                elif opt.startswith("cat="):
                    cat = opt[4:].replace("_", " ")
                    if cat not in CATEGORIES:
                        CATEGORIES.append(cat)
                    flags |= CATEGORIES.index(cat) << 16
                elif opt == "hidden":
                    flags |= MODEL_HIDDEN
                elif opt == "creator":
                    flags |= MODEL_CREATOR
                elif opt.startswith("break=") or opt.startswith("gib="):
                    # Breakables: break=GROUP shatters into the hidden gib=GROUP models (group index in flag bits 9-11)
                    group = opt.partition("=")[2]
                    if group not in BREAK_GROUPS:
                        BREAK_GROUPS.append(group)
                    k = BREAK_GROUPS.index(group) + 1
                    if k > 7:
                        raise ValueError(f"{path}: at most 7 break groups")
                    if opt.startswith("break="):
                        flags |= k << 9
                    else:
                        flags |= MODEL_HIDDEN
                        label = f"_gib{k}"
                elif opt in ("vm", "vmhands") or opt.startswith("hue="):
                    VM_OPTS.setdefault((mdl, label), {})[opt.split("=")[0]] = opt.partition("=")[2] or True
            # The skin rides in the flags' top byte, out of the way of PPAK_SHAPE_*, PPAK_HIDDEN and the category
            out.append((mdl, label, shape, flags | (skin << 24)))
    return out


# Spawn menu categories, in the order props.txt first mentions them (index stored in flag bits 16-23)
CATEGORIES = []
# Break groups (glass, melon...), in the order props.txt first mentions them; flag bits 9-11 hold index + 1
BREAK_GROUPS = []
# First-person models: (model, label) -> {"vm": weapon with arms, "vmhands": arms posed by this animation
# model, "hue": degrees to turn the colours (the physics gun is the gravity gun turned blue)}
VM_OPTS = {}
VM_ARMS = "models/weapons/c_arms_citizen.mdl"


def _surface_class(surfaceprop):
    s = (surfaceprop or "").lower()
    for key, cls in SURFACES:
        if key in s:
            return cls
    return 0


def _is_vehicle(mdl_path, flags):
    path = mdl_path.lower().replace("\\", "/")
    if "/props_vehicles/" in "/" + path or os.path.basename(path) in ("buggy.mdl", "airboat.mdl"):
        return True
    category = (flags >> 16) & 0xFF
    return 0 <= category < len(CATEGORIES) and CATEGORIES[category] == "Vehicles"


def build_pack(prop_list, gmod_root, out_path, tier_name, log=print, fs=None, max_tris=None, tex_size=None,
               posed=None, report=None, cache=None):
    """Writes a .ppak and returns {model path: index in the pack} for the models that made it in.
    posed: {model path: sequence label ("" = its first)} for models drawn in an animation's pose
    (a map's prop_dynamics) rather than their reference pose.
    A manifest is written beside the pack; `cache` skips unchanged inputs."""
    tier = dict(TIERS[tier_name])
    if max_tris:
        tier["max_tris"] = max_tris
    if tex_size:
        tier["tex"] = tex_size
    fs = fs or GameFS(gmod_root)
    fingerprint = cache_key = None
    if cache is not None:
        cache_key = f"props:{os.path.abspath(out_path)}:{tier_name}"
        fingerprint = cache.model_fingerprint(
            fs, [m for m, _l, _s, _f in prop_list],
            extra=(tier_name, tier["max_tris"], tier["tex"], max_tris, tex_size, repr(prop_list),
                   repr(sorted((posed or {}).items()))))
        hit = cache.should_skip(cache_key, fingerprint)
        if hit is not None:
            log(f"  cached {out_path}")
            cached = hit.get("index") or {}
            return {k: tuple(v[:1]) + tuple(tuple(x) if isinstance(x, list) else x for x in (v[1], v[2]))
                    for k, v in cached.items()}
    own_report = report is None
    if own_report:
        report = BuildReport("props", preset=tier_name, output=out_path, command="props")
    vm_preset = PRESETS[normalize_preset(tier_name)]["viewmodel"]
    mats = MaterialLoader(fs, log=log)
    index = {}

    tex_index = {}
    tex_records = []
    txdt = bytearray()
    model_data = bytearray()
    mesh_data = bytearray()
    vert_data = bytearray()
    idx_data = bytearray()
    nmodels = nmeshes = nverts = nidx = 0
    hull_data = bytearray()  # per model: first piece, piece count, first point, point count
    hull_pieces = []         # (first plane, plane count)
    hull_planes_out = []     # (nx, ny, nz, d), model space
    hull_points = []         # contact sample points, model space

    def texture_for(path, requester=""):
        nonlocal txdt
        if path in tex_index:
            mats.check_material(mats.get(path, requester=requester), requester)
            return tex_index[path]
        mat = mats.get(path, requester=requester)
        keep_alpha = mat.alphatest or mat.translucent
        limit = choose_texture_size(role_for_material(path, default="prop"), tier["tex"])
        img = mats.load_texture(mat, limit, requester=requester)
        pt = pspimage.convert(img, limit, keep_alpha) if img else pspimage.solid((180, 180, 180))
        flags = (BATCH_ALPHATEST if mat.alphatest else 0) | (BATCH_TRANSLUCENT if mat.translucent else 0)
        clut_ofs = len(txdt)
        txdt += pt.clut
        lv = []
        for lvl in pt.levels:
            txdt += b"\0" * ((-len(txdt)) % 16)
            lv.append(len(txdt))
            txdt += lvl
        txdt += b"\0" * ((-len(txdt)) % 16)
        tex_index[path] = len(tex_records)
        tex_records.append((pt.width, pt.height, len(pt.levels), flags, clut_ofs, lv))
        return tex_index[path]

    for mdl_path, label, shape, mflags in prop_list:
        low = tier.get("engine_tier", "low" if tier_name == "low" else "high") == "low"
        vm = VM_OPTS.get((mdl_path, label))
        vehicle = low and max_tris is None and not vm and _is_vehicle(mdl_path, mflags)
        skin = (mflags >> 24) & 0xFF
        mflags &= 0xFFFFFF
        source_hash, original_bytes = model_source_info(fs, mdl_path)
        before_bytes = len(txdt) + len(model_data) + len(mesh_data) + len(vert_data) + len(idx_data) + len(hull_data)
        # View models use their own preset budget and LOD, unless a caller overrides the budget
        # (the map's static props pass one).
        vm_low = (vm and vm.get("vm") and not vm.get("vmhands") and max_tris is None)
        try:
            if vm and vm.get("vmhands"):
                if max_tris is None:
                    arms_tris = vm_preset["arms_tris"]
                else:
                    arms_tris = viewmodel_arms_budget(tier["max_tris"])
                m = load_arms_only(fs, mdl_path, VM_ARMS, arms_tris)
            elif vm_low:
                m = load_viewmodel(fs, mdl_path, VM_ARMS, vm_preset["max_tris"], skin,
                                   arms_tris=vm_preset["arms_tris"], root_lod=vm_preset["root_lod"])
            elif vehicle:
                m = load_model(fs, mdl_path, tier.get("vehicle_max_tris", LOW_VEHICLE_MAX_TRIS), skin,
                               root_lod=tier.get("vehicle_root_lod", LOW_VEHICLE_ROOT_LOD))
            else:
                m = load_model(fs, mdl_path, tier["max_tris"], skin, root_lod=tier["root_lod"])
                if m is not None and posed and mdl_path in posed:
                    pose_in_sequence(fs, mdl_path, m, posed[mdl_path])
            if m is not None and vm and vm.get("hue"):
                for mesh in [x for x in m.meshes if not getattr(x, "is_arms", False)]:
                    mesh.material = f"hue{vm['hue']}:{mesh.material}"
        except (ValueError, struct.error, IndexError, KeyError) as e:
            log(f"  skip {mdl_path}: {e}")
            report.skip(mdl_path, f"{type(e).__name__}: {e}", original_bytes=original_bytes, hash=source_hash)
            continue
        if m is None:
            log(f"  skip {mdl_path}: not found")
            report.skip(mdl_path, "model not found or no valid LOD", original_bytes=original_bytes, hash=source_hash)
            continue
        size = [m.maxs[k] - m.mins[k] for k in range(3)]
        volume = max(1.0, size[0] * size[1] * size[2])
        mass = m.mass if m.mass else min(1000.0, max(2.0, volume * 0.0004))
        first_mesh = nmeshes
        for mesh in m.meshes:
            tex = texture_for(mesh.material, mdl_path)
            flags = tex_records[tex][3]
            mesh_data += struct.pack("<4I2H", nverts, len(mesh.verts), nidx, len(mesh.tris) * 3, tex, flags)
            for v in mesh.verts:
                vert_data += struct.pack("<8f", *v)
            for t in mesh.tris:
                idx_data += struct.pack("<3H", *t)
            nverts += len(mesh.verts)
            nidx += len(mesh.tris) * 3
            nmeshes += 1
        # Collision shape: the .phy's convex pieces unless props.txt asked for a primitive
        pieces = []
        if shape in (SHAPE_AUTO, SHAPES["hull"]) and not vm:
            pieces = read_convex_pieces(fs.read(mdl_path[:-4] + ".phy"))[:HULL_MAX_PIECES]
            pieces = align_to_mesh(pieces, [v[5:8] for mesh in m.meshes for v in mesh.verts])
        first_piece, first_point = len(hull_pieces), len(hull_points)
        if pieces:
            shape = SHAPES["hull"]
            for pc in pieces:
                planes = hull_planes(simplify(pc, HULL_PIECE_POINTS))[:32]
                hull_pieces.append((len(hull_planes_out), len(planes)))
                hull_planes_out.extend(planes)
            hull_points.extend(simplify([p for pc in pieces for p in pc], HULL_SAMPLE_POINTS))
        elif shape < 0:
            shape = SHAPES["box"]
        hull_data.extend(struct.pack("<4I", first_piece, len(hull_pieces) - first_piece, first_point,
                                     len(hull_points) - first_point))

        name = label.encode("latin-1")[:31]
        surface = _surface_class(m.surfaceprop)
        model_data += struct.pack("<32s6ff5I", name, *m.mins, *m.maxs, mass, first_mesh, len(m.meshes),
                                  m.tris, shape | mflags, surface)
        index[mdl_path] = (nmodels, m.mins, m.maxs)
        nmodels += 1
        after_bytes = len(txdt) + len(model_data) + len(mesh_data) + len(vert_data) + len(idx_data) + len(hull_data)
        warnings = [issue.message for issue in mats.report.for_requester(mdl_path)]
        report.add(mdl_path, original_bytes=original_bytes, converted_bytes=max(0, after_bytes - before_bytes),
                   hash=source_hash, lod=m.lod, triangles=m.tris, warnings=warnings, output=out_path,
                   label=label)
        log(f"  {label:24s} {m.tris:4d} tris (lod {m.lod})  mass {mass:6.1f}  "
            f"size {size[0]:.0f}x{size[1]:.0f}x{size[2]:.0f}  {m.surfaceprop or '-'}"
            f"{f'  hull {len(pieces)} pieces' if pieces else ''}")

    w = PmapWriter(PPAK_MAGIC, PPAK_VERSION)
    w.add("MDLS", model_data, nmodels)
    w.add("MESH", mesh_data, nmeshes)
    w.add("VERT", vert_data, nverts)
    w.add("INDX", idx_data, nidx)
    w.add("TEXS", bytes(32 * len(tex_records)), len(tex_records))
    w.add("TXDT", txdt, len(txdt))
    w.add("CATS", b"".join(struct.pack("<24s", c.encode()[:23]) for c in CATEGORIES), len(CATEGORIES))
    w.add("HULL", hull_data, nmodels)
    w.add("HPCE", b"".join(struct.pack("<2I", *p) for p in hull_pieces), len(hull_pieces))
    w.add("HPLN", b"".join(struct.pack("<4f", *p) for p in hull_planes_out), len(hull_planes_out))
    w.add("HPNT", b"".join(struct.pack("<3f", *p) for p in hull_points), len(hull_points))
    base = w.section_offset("TXDT")
    tex_data = bytearray()
    for width, height, levels, flags, clut_ofs, level_ofs in tex_records:
        lv = [base + o for o in level_ofs] + [0] * (5 - len(level_ofs))
        tex_data += struct.pack("<HHBBHI5I", width, height, levels, flags, 0, base + clut_ofs, *lv)
    w.replace("TEXS", tex_data)
    w.write(out_path)
    log(f"  wrote {out_path}: {nmodels} props, {len(tex_records)} textures, {size_change(w.raw_size, w.stored_size)}")
    if own_report:
        report.write()
        report.log_summary(log)
    if cache is not None:
        cache.record(cache_key, fingerprint, [out_path, manifest_path(out_path)],
                     index={k: [v[0], list(v[1]), list(v[2])] for k, v in index.items()})
    return index
