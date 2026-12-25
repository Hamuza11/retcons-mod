"""Animated first-person weapons (data/vmodels.pvmd) for psp/src/vmodel.c.

GMod's c_ weapon models carry the animations (draw, idle, fire, reload...), and the player's arms
(c_arms_citizen.mdl) are a separate model bone-merged onto the weapon's skeleton: each arm bone follows
the weapon bone of the same name. This bakes both into one rigidly skinned mesh (each vertex follows its
heaviest bone) with per-frame bone matrices, like the NPC pack, so the game does one matrix multiply per
vertex. Everything is in view space as Source draws it: origin at the eye, +X forward, +Y left, +Z up.

The matrices are 16-bit fixed point (rotation x 16384, position x 64): half the size of floats, which
matters on the 32MB machines.

Sections (same container as .pmap):
  "VMDL": {char name[24] (props.txt label, "_vm_pistol"); u32 first_mesh, num_meshes; u32 num_bones;
           u32 seq[VM_KINDS] (0xFFFFFFFF = none); float mins[3], maxs[3]}
  "MESH": {u32 first_vertex, num_vertices, first_index, num_indices; u16 tex, flags}
  "VERT": {float u, v, nx, ny, nz, x, y, z; u32 bone}
  "INDX": u16
  "SEQS": {u32 num_frames; float fps; u32 loop; u32 first_matrix}
  "MATQ": s16[12] per bone per frame (frame-major): rows of 3x4, rotation / 16384, position / 64
  "TEXS" / "TXDT": as in .pmap
"""

import os
import struct

from . import pspimage
from .animation import AnimDesc, Skeleton, StudioFile, mat_mul, quat_matrix
from .cache import model_source_info
from .config import preset_suffix, viewmodel_tiers
from .materials import MaterialLoader
from .texture.importance import choose_texture_size, role_for_material
from .pakpack import size_change
from .pmap import BATCH_ALPHATEST, BATCH_TRANSLUCENT, PmapWriter
from .props import VM_ARMS, VM_OPTS, read_prop_list
from .report import BuildReport, manifest_path
from .viewmodels import load_viewmodel_parts
from .vpk import GameFS

PVMD_MAGIC = b"PVMD"
PVMD_VERSION = 1

# What vmodel.c plays, in its order (VM_IDLE...), and the activities that provide each. The crowbar's
# fire is a miss and its alt a hit.
KINDS = ["idle", "draw", "fire", "alt", "reload", "reload_start", "reload_end", "pump"]
ACTS = {
    "idle": ["ACT_VM_IDLE"],
    "draw": ["ACT_VM_DRAW"],
    "fire": ["ACT_VM_PRIMARYATTACK", "ACT_VM_MISSCENTER", "ACT_VM_THROW"],  # throw: grenades, bugbait
    "alt": ["ACT_VM_HITCENTER", "ACT_VM_SECONDARYATTACK"],
    "reload": ["ACT_VM_RELOAD"],
    "reload_start": ["ACT_SHOTGUN_RELOAD_START"],
    "reload_end": ["ACT_SHOTGUN_RELOAD_FINISH"],
    "pump": ["ACT_SHOTGUN_PUMP"],
}
MAX_PALETTE = 96  # vmodel.c's limit

# Baking rates: the long idles (breathing) are slow, the actions need more frames.
# Presets come from config.py; each row has tex/skin_tex/budgets/rates and LOD overrides.
TIERS = viewmodel_tiers()


def _find(sk, kind):
    for act in ACTS[kind]:
        for fi, f in enumerate(sk.files):
            for _label, a, anim, flags in f.sequences():
                if a == act and 0 <= anim < f.num_anims:
                    desc = AnimDesc(f, anim)
                    if desc.flags & 0x0004:  # delta: a gesture layer, not a pose
                        continue
                    return fi, desc, bool(flags & 1)
    return None


def _world(sk, pose):
    world = []
    for bi, bone in enumerate(sk.bones):
        pos, quat = pose[bi]
        local = quat_matrix(quat, pos)
        world.append(mat_mul(world[bone.parent], local) if bone.parent >= 0 else local)
    return world


def _q16(m):
    out = []
    for r in range(3):
        for c in range(3):
            out.append(max(-32768, min(32767, int(round(m[r][c] * 16384.0)))))
        out.append(max(-32768, min(32767, int(round(m[r][3] * 64.0)))))
    return out


def build_vmodels(prop_list, gmod_root, out_path, tier_name, log=print, report=None, cache=None):
    tier = TIERS[tier_name]
    fs = GameFS(gmod_root)
    vm_models = [(mdl, label, flags) for mdl, label, _shape, flags in prop_list
                 if VM_OPTS.get((mdl, label), {}).get("vm")]
    cache_key = fingerprint = None
    if cache is not None:
        cache_key = f"vmodels:{os.path.abspath(out_path)}:{tier_name}"
        fingerprint = cache.model_fingerprint(
            fs, [m for m, _l, _f in vm_models] + [VM_ARMS],
            extra=(tier_name, repr(tier), repr(prop_list),
                   repr(sorted((k, VM_OPTS[k]) for k in VM_OPTS))))
        hit = cache.should_skip(cache_key, fingerprint)
        if hit is not None:
            log(f"  cached {out_path}")
            return
    own_report = report is None
    if own_report:
        report = BuildReport("vmodels", preset=tier_name, output=out_path, command="vmodels")
    mats = MaterialLoader(fs, log=log)
    tex_index, tex_records = {}, []
    txdt = bytearray()
    vm_data, mesh_data, vert_data, idx_data, seq_data, mat_data = (bytearray() for _ in range(6))
    counts = {"vm": 0, "mesh": 0, "vert": 0, "idx": 0, "seq": 0, "mat": 0}

    def texture_for(path, size=None, requester="", role=None):
        nonlocal txdt
        size = tier["tex"] if size is None else size
        size = choose_texture_size(role or role_for_material(path, default="viewmodel"), size)
        key = (path, size)
        if key in tex_index:
            mats.check_material(mats.get(path, requester=requester), requester)
            return tex_index[key]
        mat = mats.get(path, requester=requester)
        keep_alpha = mat.alphatest or mat.translucent
        img = mats.load_texture(mat, size, requester=requester)
        pt = pspimage.convert(img, size, keep_alpha) if img else pspimage.solid((180, 180, 180))
        flags = (BATCH_ALPHATEST if mat.alphatest else 0) | (BATCH_TRANSLUCENT if mat.translucent else 0)
        clut = len(txdt)
        txdt += pt.clut
        lv = []
        for lvl in pt.levels:
            txdt += b"\0" * ((-len(txdt)) % 16)
            lv.append(len(txdt))
            txdt += lvl
        txdt += b"\0" * ((-len(txdt)) % 16)
        tex_index[key] = len(tex_records)
        tex_records.append((pt.width, pt.height, len(pt.levels), flags, clut, lv))
        return tex_index[key]

    try:
        StudioFile(fs, VM_ARMS)
    except (ValueError, struct.error) as e:
        log(f"  skip vmodels: {e} (using the prop pack's still weapon models instead)")
        for mdl, label, _flags in vm_models:
            source_hash, original_bytes = model_source_info(fs, mdl)
            report.skip(mdl, f"arms model unreadable: {e}", original_bytes=original_bytes, hash=source_hash, label=label)
        if own_report:
            report.write()
            report.log_summary(log)
        return
    for mdl, label, _shape, flags in prop_list:
        vm = VM_OPTS.get((mdl, label))
        if not vm or not vm.get("vm"):
            continue
        skin = (flags >> 24) & 0xFF
        source_hash, original_bytes = model_source_info(fs, mdl)
        before_bytes = sum(len(x) for x in (txdt, vm_data, mesh_data, vert_data, idx_data, seq_data, mat_data))
        try:
            sk = Skeleton(fs, mdl)
            weapon, arms = load_viewmodel_parts(fs, mdl, VM_ARMS, tier["max_tris"], skin, tier["root_lod"],
                                                weapon_tris=tier["weapon_tris"], arms_tris=tier["arms_tris"])
        except (ValueError, struct.error, IndexError, KeyError) as e:
            log(f"  skip {label}: {e}")
            report.skip(mdl, f"{type(e).__name__}: {e}", original_bytes=original_bytes, hash=source_hash, label=label)
            continue
        if weapon is None:
            log(f"  skip {label}: not found")
            report.skip(mdl, "model not found or no valid LOD", original_bytes=original_bytes, hash=source_hash, label=label)
            continue
        if arms is None:
            log(f"  skip {label}: arms model has no valid hand LOD")
            report.skip(mdl, "arms model has no valid hand LOD", original_bytes=original_bytes,
                        hash=source_hash, label=label)
            continue

        # Palette entries: ("w", weapon bone) or ("a", arm bone, the matched weapon bone)
        follow = list(arms.bone_map)
        entries, index = [], {}

        def entry(key):
            if key not in index:
                index[key] = len(entries)
                entries.append(key)
            return index[key]

        meshes = []  # (material, [(vertex, palette index)], tris)
        for mesh in weapon.meshes:
            material = f"hue{vm['hue']}:{mesh.material}" if vm.get("hue") else mesh.material
            meshes.append((material, [(v, entry(("w", b))) for v, b in zip(mesh.verts, mesh.bones)], mesh.tris, False))
        for mesh in arms.meshes:
            verts = []
            for v, ab in zip(mesh.verts, mesh.bones):
                target = follow[ab] if 0 <= ab < len(follow) else -1
                if target < 0:
                    raise ValueError(f"arms bone {ab} has no weapon match")
                verts.append((v, entry(("a", ab, target))))
            if mesh.tris:
                meshes.append((mesh.material, verts, mesh.tris, True))
        if len(entries) > MAX_PALETTE:
            log(f"  skip {label}: {len(entries)} skinned bones (the game handles {MAX_PALETTE})")
            report.skip(mdl, f"{len(entries)} skinned bones (limit {MAX_PALETTE})", original_bytes=original_bytes,
                        hash=source_hash, label=label)
            continue

        def palette(world):
            out = []
            for e in entries:
                if e[0] == "w":
                    out.append(mat_mul(world[e[1]], sk.bones[e[1]].pose_to_bone))
                else:
                    out.append(mat_mul(world[e[2]], arms.arm_bones[e[1]].pose_to_bone))
            if len(out) != len(entries):
                raise ValueError("incomplete view-model palette")
            return out

        first_mesh = counts["mesh"]
        for material, verts, tris, is_arms in meshes:
            tex = texture_for(material, tier["skin_tex"] if is_arms else tier["tex"],
                              requester=mdl, role="hand" if is_arms else "weapon")
            mesh_data += struct.pack("<4I2H", counts["vert"], len(verts), counts["idx"], len(tris) * 3, tex,
                                     tex_records[tex][3])
            for v, p in verts:
                vert_data += struct.pack("<8fI", *v, p)
            for t in tris:
                idx_data += struct.pack("<3H", *t)
            counts["vert"] += len(verts)
            counts["idx"] += len(tris) * 3
            counts["mesh"] += 1

        seq_ids, baked, bounds_pal = [], [], None
        for kind in KINDS:
            found = _find(sk, kind)
            if not found:
                seq_ids.append(0xFFFFFFFF)
                continue
            fi, desc, loop = found
            if kind == "idle":
                loop = True
            rate, cap = (tier["idle_fps"], tier["idle_max"]) if kind == "idle" else (tier["fps"], tier["max"])
            duration = max(1, desc.num_frames - 1) / desc.fps
            nframes = max(1, min(cap, int(round(duration * rate)) + (0 if loop else 1)))
            fps = (nframes - (0 if loop else 1)) / duration if duration > 0 and nframes > 1 else rate
            first = counts["mat"]
            for i in range(nframes):
                frame_f = min(desc.num_frames - 1, i / fps * desc.fps) if fps > 0 else 0.0
                pal = palette(_world(sk, sk.local_pose(fi, desc, frame_f)))
                if kind == "idle" and i == 0:
                    bounds_pal = pal
                for m in pal:
                    mat_data += struct.pack("<12h", *_q16(m))
                counts["mat"] += len(pal)
            seq_data += struct.pack("<IfII", nframes, fps, 1 if loop else 0, first)
            seq_ids.append(counts["seq"])
            counts["seq"] += 1
            baked.append(f"{kind} {nframes}f")
        if seq_ids[0] == 0xFFFFFFFF:
            log(f"  {label}: no idle animation")

        # Bounds of the idle pose, for culling and the PS2's VU1 path
        lo, hi = [1e9] * 3, [-1e9] * 3
        for _mat, verts, _t, _arms in meshes:
            for v, p in verts:
                m = bounds_pal[p] if bounds_pal else [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
                q = [m[r][0] * v[5] + m[r][1] * v[6] + m[r][2] * v[7] + m[r][3] for r in range(3)]
                lo = [min(lo[k], q[k]) for k in range(3)]
                hi = [max(hi[k], q[k]) for k in range(3)]
        vm_data += struct.pack(f"<24s3I{len(KINDS)}I6f", label.encode()[:23], first_mesh, len(meshes), len(entries),
                               *seq_ids, *lo, *hi)
        counts["vm"] += 1
        tris = sum(len(t) for _m, _v, t, _a in meshes)
        after_bytes = sum(len(x) for x in (txdt, vm_data, mesh_data, vert_data, idx_data, seq_data, mat_data))
        warnings = [issue.message for issue in mats.report.for_requester(mdl)]
        report.add(mdl, original_bytes=original_bytes, converted_bytes=max(0, after_bytes - before_bytes),
                   hash=source_hash, lod=getattr(weapon, "lod", None), triangles=tris, warnings=warnings,
                   output=out_path, label=label, arms_lod=getattr(arms, "arms_lod", None))
        log(f"  {label:14s} {tris:4d} tris, {len(entries):2d} bones: {', '.join(baked)}")

    w = PmapWriter(PVMD_MAGIC, PVMD_VERSION)
    w.add("VMDL", vm_data, counts["vm"])
    w.add("MESH", mesh_data, counts["mesh"])
    w.add("VERT", vert_data, counts["vert"])
    w.add("INDX", idx_data, counts["idx"])
    w.add("SEQS", seq_data, counts["seq"])
    w.add("MATQ", mat_data, counts["mat"])
    w.add("TEXS", bytes(32 * len(tex_records)), len(tex_records))
    w.add("TXDT", txdt, len(txdt))
    base = w.section_offset("TXDT")
    w.replace("TEXS", b"".join(struct.pack("<HHBBHI5I", tw, th, lv, fl, 0, base + co,
                                           *([base + o for o in lo_] + [0] * (5 - len(lo_))))
                               for tw, th, lv, fl, co, lo_ in tex_records))
    w.write(out_path)
    log(f"  wrote {out_path}: {counts['vm']} weapons, {size_change(w.raw_size, w.stored_size)}")
    if own_report:
        report.write()
        report.log_summary(log)
    if cache is not None:
        cache.record(cache_key, fingerprint, [out_path, manifest_path(out_path)])


def build_from_list(list_path, gmod_root, out_dir, tier_names, log=print, cache=None):
    import os

    plist = read_prop_list(list_path)  # also fills VM_OPTS
    for t in tier_names:
        log(f"vmodels [{t}]")
        suffix = preset_suffix(t) if t != "ps2" else ".ps2"
        build_vmodels(plist, gmod_root, os.path.join(out_dir, f"vmodels{suffix}.pvmd"), t, log, cache=cache)
