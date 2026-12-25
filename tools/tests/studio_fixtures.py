"""Synthetic MDL/VVD/VTX fixtures shared by the converter tests.

These follow the real record layouts: fixup tables are per mesh and per LOD, and VTX
origMeshVertID values use the gathered mesh vertex order described by the fixups.
"""

import math
import struct

MDL_VERTEX_SIZE = 48
BONE_SIZE = 216


class MemoryFS:
    def __init__(self):
        self.files = {}

    def add(self, base, mdl, vvd, vtx):
        self.files[base + ".mdl"] = mdl
        self.files[base + ".vvd"] = vvd
        self.files[base + ".dx90.vtx"] = vtx

    def read(self, path):
        return self.files.get(path)


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def box_mesh(material, bounds, n0, resolutions, bone=0):
    x0, y0, z0, x1, y1, z1 = bounds
    faces = [
        ((x1, y0, z0), (0, y1 - y0, 0), (0, 0, z1 - z0), (1, 0, 0)),
        ((x0, y0, z0), (0, 0, z1 - z0), (0, y1 - y0, 0), (-1, 0, 0)),
        ((x0, y1, z0), (0, 0, z1 - z0), (x1 - x0, 0, 0), (0, 1, 0)),
        ((x0, y0, z0), (x1 - x0, 0, 0), (0, 0, z1 - z0), (0, -1, 0)),
        ((x0, y0, z1), (x1 - x0, 0, 0), (0, y1 - y0, 0), (0, 0, 1)),
        ((x0, y0, z0), (0, y1 - y0, 0), (x1 - x0, 0, 0), (0, 0, -1)),
    ]
    verts, grids = [], []
    for base, U, V, n in faces:
        grid = []
        for j in range(n0 + 1):
            row = []
            t = j / n0
            for i in range(n0 + 1):
                s = i / n0
                p = [base[k] + U[k] * s + V[k] * t for k in range(3)]
                row.append(len(verts))
                verts.append((p[0], p[1], p[2], s, t, n[0], n[1], n[2], bone))
            grid.append(row)
        grids.append(grid)
    lods = []
    for nr in resolutions:
        check(n0 % nr == 0, "resolution must divide the base grid")
        step = n0 // nr
        tris = []
        for grid in grids:
            coarse = [[grid[j * step][i * step] for i in range(nr + 1)] for j in range(nr + 1)]
            for j in range(nr):
                for i in range(nr):
                    a, b = coarse[j][i], coarse[j][i + 1]
                    c, d = coarse[j + 1][i], coarse[j + 1][i + 1]
                    tris.append((a, b, c))
                    tris.append((b, d, c))
        lods.append(tris)
    return {"material": material, "verts": verts, "lods": lods}


def quad_strip_mesh(material, lod_count, z=0.51):
    verts = [
        (-0.4, -0.4, z, 0.0, 0.0, 0.0, 0.0, 1.0, 0),
        (0.4, -0.4, z, 1.0, 0.0, 0.0, 0.0, 1.0, 0),
        (-0.4, 0.4, z, 0.0, 1.0, 0.0, 0.0, 1.0, 0),
        (0.4, 0.4, z, 1.0, 1.0, 0.0, 0.0, 1.0, 0),
    ]
    return {"material": material, "verts": verts,
            "strip_lods": [[(2, [0, 1, 2, 3])] for _ in range(lod_count)]}


def part(name, meshes):
    return {"name": name, "models": [{"meshes": meshes}]}


def mesh_lod_count(mesh):
    return len(mesh["strip_lods"]) if "strip_lods" in mesh else len(mesh["lods"])


def used_vertex_ids(mesh, lod):
    if "strip_lods" in mesh:
        strips = mesh["strip_lods"][lod] if lod < len(mesh["strip_lods"]) else []
        return sorted({x for _flags, inds in strips for x in inds})
    tris = mesh["lods"][lod] if lod < len(mesh["lods"]) else []
    return sorted({v for t in tris for v in t})


def lod_gather_groups(mesh, num_lods):
    """[(lod, [orig vertex ids])] for one mesh, coarsest LOD first.

    A source vertex is stored once, in the group of the coarsest LOD that uses it.
    The fixup record for that LOD holds exactly those vertices.
    """
    assigned = set()
    groups = []
    for lod in range(num_lods - 1, -1, -1):
        new = [oid for oid in used_vertex_ids(mesh, lod) if oid not in assigned]
        if not new:
            continue
        groups.append((lod, new))
        assigned.update(new)
    return groups


def gather_plan(parts, num_lods):
    """{ (bp, model, mesh, orig_id): gathered mesh vertex id } for VVD fixups."""
    plan = {}
    for bp_i, bp in enumerate(parts):
        for mi, model in enumerate(bp["models"]):
            for mesh_i, mesh in enumerate(model["meshes"]):
                gid = 0
                for _lod, ids in lod_gather_groups(mesh, num_lods):
                    for oid in ids:
                        plan[(bp_i, mi, mesh_i, oid)] = gid
                        gid += 1
    return plan


def vertex_weights(v):
    """(bone, weight) pairs for a fixture vertex: an int means one bone, a list of pairs up to 3."""
    bone = v[8]
    if isinstance(bone, (tuple, list)) and bone and isinstance(bone[0], (tuple, list)):
        pairs = [(int(b), float(w)) for b, w in bone]
    elif isinstance(bone, (tuple, list)):
        pairs = [(int(b), 1.0) for b in bone]
    else:
        pairs = [(int(bone), 1.0)]
    if not 1 <= len(pairs) <= 3:
        raise AssertionError("fixture vertices support 1 to 3 bones")
    return pairs


def _pack_vertex(v):
    x, y, z, u, vv, nx, ny, nz, _bone = v[:9]
    pairs = vertex_weights(v)
    weights = [w for _b, w in pairs] + [0.0] * (3 - len(pairs))
    bones = [b for b, _w in pairs] + [0] * (3 - len(pairs))
    return (struct.pack("<3f", *weights[:3]) +
            bytes((bones[0] & 255, bones[1] & 255, bones[2] & 255, len(pairs))) +
            struct.pack("<3f3f2f", x, y, z, nx, ny, nz, u, vv))


def build_mdl(version, parts, bones=None, checksum=0):
    materials = []
    max_bone = -1
    for bodypart in parts:
        for model in bodypart["models"]:
            for mesh in model["meshes"]:
                if mesh["material"] not in materials:
                    materials.append(mesh["material"])
                for v in mesh["verts"]:
                    for b, _w in vertex_weights(v):
                        max_bone = max(max_bone, b)
    if bones is None:
        bones = [{"name": f"bone{i}", "parent": i - 1} for i in range(max_bone + 1)]
    check(len(bones) > max_bone, f"fixture needs at least {max_bone + 1} bones")
    mdl = bytearray(360)
    mdl[0:4] = b"IDST"
    struct.pack_into("<i", mdl, 4, version)
    struct.pack_into("<i", mdl, 8, checksum)

    def align4():
        while len(mdl) % 4:
            mdl.append(0)

    align4()
    tex_ofs = len(mdl)
    mdl.extend(b"\0" * (64 * len(materials)))
    align4()
    bone_ofs = len(mdl)
    mdl.extend(b"\0" * (BONE_SIZE * len(bones)))
    for i, bone in enumerate(bones):
        o = bone_ofs + i * BONE_SIZE
        name_abs = len(mdl)
        mdl.extend(bone["name"].encode("latin-1") + b"\0")
        struct.pack_into("<i", mdl, o, name_abs - o)
        struct.pack_into("<i", mdl, o + 4, bone.get("parent", -1))
        struct.pack_into("<3f", mdl, o + 32, *bone.get("pos", (0.0, 0.0, 0.0)))
        struct.pack_into("<4f", mdl, o + 44, *bone.get("quat", (0.0, 0.0, 0.0, 1.0)))
        pose = bone.get("pose_to_bone")
        if pose is None:
            pose = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
        struct.pack_into("<12f", mdl, o + 96, *pose)
    align4()
    struct.pack_into("<2i", mdl, 156, len(bones), bone_ofs)
    skin_ofs = len(mdl)
    mdl.extend(b"".join(struct.pack("<h", i) for i in range(len(materials))))
    align4()
    struct.pack_into("<4i", mdl, 204, len(materials), tex_ofs, 0, 0)
    if materials:
        struct.pack_into("<3i", mdl, 220, len(materials), 1, skin_ofs)
    else:
        struct.pack_into("<3i", mdl, 220, 0, 0, 0)
    bp_ofs = len(mdl)
    struct.pack_into("<2i", mdl, 232, len(parts), bp_ofs)
    mdl.extend(b"\0" * (16 * len(parts)))

    first_vertex = 0
    for bpi, bodypart in enumerate(parts):
        bpo = bp_ofs + bpi * 16
        models_ = bodypart["models"]
        model_array = len(mdl)
        mdl.extend(b"\0" * (148 * len(models_)))
        name_abs = len(mdl)
        mdl.extend(bodypart["name"].encode("latin-1") + b"\0")
        struct.pack_into("<4i", mdl, bpo, name_abs - bpo, len(models_), 0, model_array - bpo)
        for mi, model in enumerate(models_):
            mo = model_array + mi * 148
            meshes = model["meshes"]
            mesh_array = len(mdl)
            mdl.extend(b"\0" * (116 * len(meshes)))
            model_verts = sum(len(m["verts"]) for m in meshes)
            struct.pack_into("<2i", mdl, mo + 72, len(meshes), mesh_array - mo)
            struct.pack_into("<2i", mdl, mo + 80, model_verts, first_vertex * MDL_VERTEX_SIZE)
            struct.pack_into("<2i", mdl, mo + 100, 0, 0)
            local_ofs = 0
            for k, mesh in enumerate(meshes):
                meo = mesh_array + k * 116
                struct.pack_into("<4i", mdl, meo, materials.index(mesh["material"]), 0,
                                 len(mesh["verts"]), local_ofs)
                struct.pack_into("<2i", mdl, meo + 24, 0, 0)
                local_ofs += len(mesh["verts"])
            first_vertex += model_verts

    surf_abs = len(mdl)
    mdl.extend(b"metal\0")
    struct.pack_into("<i", mdl, 308, surf_abs)
    for i, name in enumerate(materials):
        s_abs = len(mdl)
        mdl.extend(name.encode("latin-1") + b"\0")
        entry = tex_ofs + i * 64
        struct.pack_into("<i", mdl, entry, s_abs - entry)
    return bytes(mdl)


def build_vvd(parts, num_lods, use_fixups, checksum=0):
    raw = []
    fixups = []
    if not use_fixups:
        for bodypart in parts:
            for model in bodypart["models"]:
                for mesh in model["meshes"]:
                    raw.extend(mesh["verts"])
    else:
        for bp_i, bp in enumerate(parts):
            for mi, model in enumerate(bp["models"]):
                for mesh_i, mesh in enumerate(model["meshes"]):
                    for lod, ids in lod_gather_groups(mesh, num_lods):
                        start = len(raw)
                        raw.extend(mesh["verts"][oid] for oid in ids)
                        fixups.append((lod, start, len(ids)))
        decoy = (0.0, 0.0, 0.0, 0.5, 0.5, 0.0, 0.0, 1.0, 254)
        decoy_idx = len(raw)
        raw.append(decoy)
        fixups.append((-1, decoy_idx, 1))
    lod_counts = []
    for root in range(8):
        if use_fixups:
            total = sum(n for lod, _src, n in fixups if 0 <= lod and lod >= root)
        else:
            total = len(raw)
        lod_counts.append(total)
    if use_fixups:
        # Make all eight header slots non-increasing, like studiomdl.
        for root in range(num_lods, 8):
            lod_counts[root] = lod_counts[num_lods - 1]
    hdr = bytearray(64)
    hdr[0:4] = b"IDSV"
    struct.pack_into("<i", hdr, 4, 4)
    struct.pack_into("<i", hdr, 8, checksum)
    struct.pack_into("<i", hdr, 12, num_lods)
    struct.pack_into("<8i", hdr, 16, *lod_counts)
    fix_start = 64 if fixups else 0
    vert_start = 64 + 12 * len(fixups) if fixups else 64
    struct.pack_into("<3i", hdr, 48, len(fixups), fix_start, vert_start)
    out = bytearray(hdr)
    if fixups:
        out.extend(b"".join(struct.pack("<3i", *f) for f in fixups))
    for v in raw:
        out.extend(_pack_vertex(v))
    return bytes(out)


def make_strip_group(spec, hdr_abs, data_abs):
    vids, strips, sg_size, sg_flags = spec
    strip_size = 35 if (sg_size == 33 or (sg_flags & 0x80)) else 27
    vdata = b"".join(struct.pack("<IH", 0, vid) + b"\0\0\0" for vid in vids)
    indices = []
    strip_meta = []
    for flags, inds in strips:
        strip_meta.append((len(inds), len(indices), flags))
        indices.extend(inds)
    idata = b"".join(struct.pack("<H", i) for i in indices)
    sdata = bytearray()
    for num_idx, idx_ofs, flags in strip_meta:
        rec = struct.pack("<4ihBii", num_idx, idx_ofs, len(vids), 0, 0, flags, 0, 0)
        if strip_size == 35:
            rec += struct.pack("<2i", 0, 0)
        check(len(rec) == strip_size, "strip header size")
        sdata.extend(rec)
    voff = data_abs - hdr_abs
    ioff = voff + len(vdata)
    soff = ioff + len(idata)
    hdr = struct.pack("<6iB", len(vids), voff, len(indices), ioff, len(strip_meta), soff, sg_flags)
    if sg_size == 33:
        hdr += struct.pack("<2i", 0, 0)
    check(len(hdr) == sg_size, "strip group header size")
    return hdr, vdata + idata + bytes(sdata)


def make_lod_block(mesh_entries):
    header_cursor = 9 * len(mesh_entries)
    mesh_sgofs = []
    for k, (mesh_flags, groups) in enumerate(mesh_entries):
        sg_base = header_cursor
        mesh_sgofs.append(sg_base - k * 9 if groups else 0)
        header_cursor += sum(g[2] for g in groups)
    out = bytearray(header_cursor)
    data_cursor = header_cursor
    for k, (mesh_flags, groups) in enumerate(mesh_entries):
        meo = k * 9
        struct.pack_into("<iiB", out, meo, len(groups), mesh_sgofs[k], mesh_flags)
        for gi, spec in enumerate(groups):
            hdr_abs = meo + mesh_sgofs[k] + gi * spec[2]
            hdr, payload = make_strip_group(spec, hdr_abs, data_cursor)
            out[hdr_abs:hdr_abs + len(hdr)] = hdr
            out.extend(payload)
            data_cursor += len(payload)
    return bytes(out)


def build_vtx(version, parts, layout=None, vtx_lods=None, sg_split=False, corrupt_lod=None,
              bad_strip_lod=None, gathered=None, checksum=0):
    default_lods = max((mesh_lod_count(mesh) for bodypart in parts for model in bodypart["models"]
                        for mesh in model["meshes"]), default=1)
    global_lods = vtx_lods if vtx_lods is not None else default_lods
    if layout is None:
        layout = "mdl49" if version >= 49 else "classic"
    base_sg = 33 if layout == "mdl49" else 25

    def model_lod_blocks(bp_i, mi, model):
        meshes = model["meshes"]
        blocks = []
        for lod in range(max(mesh_lod_count(mesh) for mesh in meshes)):
            entries = []
            for k, mesh in enumerate(meshes):
                gmap = None
                if gathered is not None:
                    gmap = {oid: gid for (b, m, me, oid), gid in gathered.items()
                            if (b, m, me) == (bp_i, mi, k)}
                    if not gmap and used_vertex_ids(mesh, lod):
                        raise AssertionError("missing gathered map for fixup fixture")
                mesh_flags = mesh.get("flags", 0)
                sg_size = 33 if (mesh_flags & 0x80) else base_sg
                sg_flags = mesh.get("sg_flags", 0x82 if sg_size == 33 else 0)
                corrupt = corrupt_lod is not None and lod == corrupt_lod
                bad_strip = bad_strip_lod is not None and lod == bad_strip_lod
                if "strip_lods" in mesh:
                    strips = mesh["strip_lods"][lod] if lod < len(mesh["strip_lods"]) else []
                    vids = sorted({x for _flags, inds in strips for x in inds})
                    local = {orig: i for i, orig in enumerate(vids)}
                    group_strips = [(flags, [local[x] for x in inds]) for flags, inds in strips]
                    if bad_strip:
                        group_strips = [(0, inds) for _flags, inds in group_strips]
                    out_vids = [gmap[x] if gmap else x for x in vids]
                    if corrupt and out_vids:
                        out_vids[0] = 65535
                    sgs = [(out_vids, group_strips, sg_size, sg_flags)]
                else:
                    tris = mesh["lods"][lod] if lod < len(mesh["lods"]) else []
                    groups = [tris]
                    if sg_split and len(tris) > 1:
                        groups = [tris[::2], tris[1::2]]
                    sgs = []
                    strip_flags = 0 if bad_strip else 1
                    for gi, group_tris in enumerate(groups):
                        if not group_tris:
                            continue
                        vids = sorted({v for t in group_tris for v in t})
                        local = {orig: i for i, orig in enumerate(vids)}
                        out_vids = [gmap[v] if gmap else v for v in vids]
                        if corrupt and gi == 0 and out_vids:
                            out_vids[0] = 65535
                        indices = [local[v] for t in group_tris for v in t]
                        sgs.append((out_vids, [(strip_flags, indices)], sg_size, sg_flags))
                entries.append((mesh_flags, sgs))
            blocks.append(entries)
        return blocks

    def bp_rest(bodypart, bp_i):
        models_ = bodypart["models"]
        out = bytearray(8 * len(models_))
        for mi, model in enumerate(models_):
            mo = mi * 8
            lod_blocks = model_lod_blocks(bp_i, mi, model)
            nl = len(lod_blocks)
            tail = bytearray(12 * nl)
            for lod, entries in enumerate(lod_blocks):
                lo = lod * 12
                block = make_lod_block(entries)
                struct.pack_into("<ii", tail, lo, len(entries), len(tail) - lo)
                tail.extend(block)
            struct.pack_into("<ii", out, mo, nl, len(out) - mo)
            out.extend(tail)
        return bytes(out)

    header = bytearray(36)
    struct.pack_into("<i", header, 0, 7)
    struct.pack_into("<i", header, 16, checksum)
    struct.pack_into("<i", header, 20, global_lods)
    struct.pack_into("<ii", header, 28, len(parts), 36)
    out = bytearray(header)
    out.extend(b"\0" * (8 * len(parts)))
    for bpi, bodypart in enumerate(parts):
        rest_start = len(out)
        bpo = 36 + bpi * 8
        struct.pack_into("<ii", out, bpo, len(bodypart["models"]), rest_start - bpo)
        out.extend(bp_rest(bodypart, bpi))
    return bytes(out)


def add_fixture(fs, name, parts, version=44, use_fixups=False, bones=None, checksum=0, layout=None,
                vtx_lods=None, sg_split=False, corrupt_lod=None, bad_strip_lod=None, num_lods=None):
    if num_lods is None:
        num_lods = vtx_lods or max((mesh_lod_count(mesh) for bodypart in parts
                                    for model in bodypart["models"] for mesh in model["meshes"]),
                                   default=1)
    base = "models/test/" + name
    gathered = gather_plan(parts, num_lods) if use_fixups else None
    if use_fixups:
        for bp in parts:
            for model in bp["models"]:
                for mesh in model["meshes"]:
                    if len(mesh["verts"]) != len(used_vertex_ids(mesh, 0)):
                        raise AssertionError("fixup fixtures expect every LOD 0 vertex to be used")
    fs.add(base, build_mdl(version, parts, bones=bones, checksum=checksum),
           build_vvd(parts, num_lods, use_fixups, checksum=checksum),
           build_vtx(version, parts, layout=layout, vtx_lods=vtx_lods, sg_split=sg_split,
                     corrupt_lod=corrupt_lod, bad_strip_lod=bad_strip_lod, gathered=gathered,
                     checksum=checksum))
    return base + ".mdl"


def validate_model(m, budget=None):
    check(m is not None, "loader returned None")
    check(m.meshes, "model has no meshes")
    check(struct.calcsize("<8f") == 32 and struct.calcsize("<3H") == 6, "PPAK vertex/index strides")
    total = 0
    winding_score = 0.0
    for mesh in m.meshes:
        nv = len(mesh.verts)
        total += len(mesh.tris)
        check(nv > 0 and nv < 65536, "vertex count is packable in 16 bits")
        check(len(mesh.bones) == nv and len(mesh.src) == nv, "per-vertex arrays have matching lengths")
        vbuf = bytearray()
        for v in mesh.verts:
            check(len(v) == 8, "vertex tuple has 8 floats")
            check(all(isinstance(x, (int, float)) and math.isfinite(x) for x in v), "vertex values are finite")
            check(v[2] * v[2] + v[3] * v[3] + v[4] * v[4] > 1e-8, "vertex normal is valid")
            vbuf.extend(struct.pack("<8f", *v))
        check(len(vbuf) == 32 * nv, "PPAK VERT buffer is 32 bytes per vertex")
        ibuf = bytearray()
        for tri in mesh.tris:
            check(len(tri) == 3 and len(set(tri)) == 3, "triangle indices are distinct")
            check(all(isinstance(i, int) and 0 <= i < nv for i in tri), "triangle index in bounds")
            pa, pb, pc = mesh.verts[tri[0]][5:], mesh.verts[tri[1]][5:], mesh.verts[tri[2]][5:]
            e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
            e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
            cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2],
                  e1[0] * e2[1] - e1[1] * e2[0])
            check(cr[0] * cr[0] + cr[1] * cr[1] + cr[2] * cr[2] > 1e-12, "triangle is not degenerate")
            na, nb, nc = mesh.verts[tri[0]][2:5], mesh.verts[tri[1]][2:5], mesh.verts[tri[2]][2:5]
            winding_score += cr[0] * (na[0] + nb[0] + nc[0]) + cr[1] * (na[1] + nb[1] + nc[1]) + cr[2] * (na[2] + nb[2] + nc[2])
            ibuf.extend(struct.pack("<3H", *tri))
        check(len(ibuf) == 6 * len(mesh.tris), "PPAK INDX buffer is 6 bytes per triangle")
    check(total == m.tris and total > 0, "model triangle count is consistent")
    check(winding_score > 0, "triangles are wound counter-clockwise from outside")
    for k in range(3):
        check(math.isfinite(m.mins[k]) and math.isfinite(m.maxs[k]) and m.mins[k] <= m.maxs[k], "bounds are valid")
    if budget is not None:
        check(total <= budget, f"decimated output {total} exceeds target {budget}")
    return total


# --- Weapon / arms skeletal fixtures ---------------------------------------------------------------

def arm_bone_table(include_fingers=True, sides=("l", "r"), include_twist=False):
    """Hierarchy of ValveBiped arm bones; returns (bone dicts, {name: index})."""
    bones, index = [], {}

    def add(name, parent):
        index[name] = len(bones)
        bones.append({"name": name, "parent": parent})
        return index[name]

    root = add("weapon_root", -1)
    for side in sides:
        upper = add(f"valvebiped.bip01_{side}_upperarm", root)
        fore = add(f"valvebiped.bip01_{side}_forearm", upper)
        if include_twist:
            add(f"valvebiped.bip01_{side}_wrist", fore)
            add(f"valvebiped.bip01_{side}_ulna", fore)
        hand = add(f"valvebiped.bip01_{side}_hand", fore)
        if include_fingers:
            for f in range(5):
                prev = hand
                for k in ("", "1", "2"):
                    prev = add(f"valvebiped.bip01_{side}_finger{f}{k}", prev)
    return bones, index


def flat_bones(names):
    """Flat skeleton with the given bone names (parent -1), for merge and error tests."""
    return [{"name": n, "parent": -1} for n in names]


def arms_parts(bones, index, include_fingers=True, sides="lr", hands="lr", lod2=True,
               extra_bone=None, extra_bones=()):
    """Synthetic arms: two dense palms, five finger boxes per hand on finger segment 0.

    The palms have two embedded LODs (dense then coarse); the finger boxes exist only in
    LOD 0, like a real model whose LOD 1 merged the fingers into the hand.
    """
    meshes = []
    for side in sides:
        is_left = side == "l"
        x0 = -0.75 if is_left else 0.15
        hand = index[f"valvebiped.bip01_{side}_hand"]
        if side in hands:
            meshes.append(box_mesh("arms/skin", (x0, 0.0, 0.0, x0 + 0.5, 0.25, 0.2), 4,
                                   [4, 2] if lod2 else [4], bone=hand))
        if include_fingers and side in hands:
            for f in range(5):
                b = index[f"valvebiped.bip01_{side}_finger{f}"]
                y0 = 0.25 + f * 0.08
                meshes.append(box_mesh("arms/skin", (x0 + 0.1, y0, 0.05, x0 + 0.25, y0 + 0.05, 0.12),
                                       1, [1], bone=b))
    if extra_bone is not None:
        b = index[extra_bone]
        meshes.append(box_mesh("arms/sleeve", (-0.2, -0.4, 0.0, 0.2, -0.1, 0.2), 2, [2], bone=b))
    for k, name in enumerate(extra_bones):
        b = index[name]
        x0 = -0.35 + 0.15 * k
        meshes.append(box_mesh("arms/sleeve", (x0, -0.4, 0.0, x0 + 0.1, -0.1, 0.2), 1, [1], bone=b))
    return [part("arms", meshes)]


def weapon_parts(bone, n0=8, resolutions=(8,), material="weapon/body", bounds=(0.0, 0.0, 0.05, 1.2, 0.2, 0.25)):
    return [part("weapon", [box_mesh(material, bounds, n0, list(resolutions), bone=bone)])]
