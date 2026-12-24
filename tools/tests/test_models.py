#!/usr/bin/env python3
"""Self-test for the studio model loader (.mdl/.vvd/.vtx) and .low mesh generation.

Run from the retcons-mod folder:
    python3 tools/tests/test_models.py

It builds small synthetic Source models in memory (a weapon/viewmodel, an HL2 prop with embedded
LODs, a Portal 2 MDL v49 prop with 33/35-byte VTX headers, and a skinned ragdoll with VVD fixups)
and checks LOD choice, decimation, index bounds, triangle validity, UV/normal/bone preservation, and
the 32-byte PPAK vertex buffer layout.
"""

import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from bspconv import models  # noqa: E402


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


# --- Synthetic Source geometry ---------------------------------------------------------------------

def box_mesh(material, bounds, n0, resolutions, bone=0):
    """A box with independent vertices per face (UV seams) and optional coarse embedded LODs.

    Lower LODs use only vertices that exist in LOD 0, like real Source LODs."""
    x0, y0, z0, x1, y1, z1 = bounds
    faces = [
        ((x1, y0, z0), (0, y1 - y0, 0), (0, 0, z1 - z0), (1, 0, 0)),
        ((x0, y0, z0), (0, 0, z1 - z0), (0, y1 - y0, 0), (-1, 0, 0)),
        ((x0, y1, z0), (0, 0, z1 - z0), (x1 - x0, 0, 0), (0, 1, 0)),
        ((x0, y0, z0), (x1 - x0, 0, 0), (0, 0, z1 - z0), (0, -1, 0)),
        ((x0, y0, z1), (x1 - x0, 0, 0), (0, y1 - y0, 0), (0, 0, 1)),
        ((x0, y0, z0), (0, y1 - y0, 0), (x1 - x0, 0, 0), (0, 0, -1)),
    ]
    verts = []
    grids = []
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
    """A small quad stored as one STRIP_IS_TRISTRIP strip over orig vertex ids 0..3."""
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


# --- Synthetic .mdl / .vvd / .vtx writers ----------------------------------------------------------

def build_mdl(version, parts):
    materials = []
    for bodypart in parts:
        for model in bodypart["models"]:
            for mesh in model["meshes"]:
                if mesh["material"] not in materials:
                    materials.append(mesh["material"])
    mdl = bytearray(336)
    mdl[0:4] = b"IDST"
    struct.pack_into("<i", mdl, 4, version)

    def align4():
        while len(mdl) % 4:
            mdl.append(0)

    align4()
    tex_ofs = len(mdl)
    mdl.extend(b"\0" * (64 * len(materials)))
    align4()
    skin_ofs = len(mdl)
    mdl.extend(b"".join(struct.pack("<h", i) for i in range(len(materials))))
    align4()
    struct.pack_into("<4i", mdl, 204, len(materials), tex_ofs, 0, 0)
    struct.pack_into("<3i", mdl, 220, len(materials), 1, skin_ofs)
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
            struct.pack_into("<4i", mdl, mo + 72, len(meshes), mesh_array - mo, model_verts, first_vertex * 48)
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


def build_vvd(parts, num_lods, use_fixups):
    chunks = []
    for bodypart in parts:
        for model in bodypart["models"]:
            for mesh in model["meshes"]:
                chunks.append(mesh["verts"])
    final = [v for chunk in chunks for v in chunk]

    def pack_vertex(v):
        x, y, z, u, vv, nx, ny, nz, bone = v
        return (struct.pack("<3f", 1.0, 0.0, 0.0) + bytes((bone & 255, 0, 0, 1)) +
                struct.pack("<3f3f2f", x, y, z, nx, ny, nz, u, vv))

    if use_fixups:
        raw = []
        raw_start = {}
        for ci in range(len(chunks) - 1, -1, -1):
            raw_start[ci] = len(raw)
            raw.extend(chunks[ci])
        decoy = (0.0, 0.0, 0.0, 0.5, 0.5, 0.0, 0.0, 1.0, 254)
        decoy_idx = len(raw)
        raw.append(decoy)
        fixups = [(0, raw_start[ci], len(chunk)) for ci, chunk in enumerate(chunks)]
        fixups.append((-1, decoy_idx, 1))  # root LOD 0 ignores negative-LOD fixups
    else:
        raw = final
        fixups = []

    hdr = bytearray(64)
    hdr[0:4] = b"IDSV"
    struct.pack_into("<i", hdr, 4, 4)
    struct.pack_into("<i", hdr, 12, num_lods)
    struct.pack_into("<8i", hdr, 16, len(raw), 0, 0, 0, 0, 0, 0, 0)
    fix_start = 64 if fixups else 0
    vert_start = 64 + 12 * len(fixups) if fixups else 64
    struct.pack_into("<3i", hdr, 48, len(fixups), fix_start, vert_start)
    out = bytearray(hdr)
    if fixups:
        out.extend(b"".join(struct.pack("<3i", *f) for f in fixups))
    for v in raw:
        out.extend(pack_vertex(v))
    return bytes(out)


def make_strip_group(spec, hdr_abs, data_abs):
    """Builds one strip-group header and its payload. Offsets are relative to the group header."""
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
    """Strip-group headers are a contiguous array per mesh; their data follows the headers."""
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
        sgofs = mesh_sgofs[k]
        for gi, spec in enumerate(groups):
            hdr_abs = meo + sgofs + gi * spec[2]
            hdr, payload = make_strip_group(spec, hdr_abs, data_cursor)
            out[hdr_abs:hdr_abs + len(hdr)] = hdr
            out.extend(payload)
            data_cursor += len(payload)
    return bytes(out)


def build_vtx(version, parts, layout=None, vtx_lods=None, sg_split=False, corrupt_lod=None):
    default_lods = max((mesh_lod_count(mesh) for bodypart in parts for model in bodypart["models"]
                        for mesh in model["meshes"]), default=1)
    global_lods = vtx_lods if vtx_lods is not None else default_lods
    if layout is None:
        layout = "mdl49" if version >= 49 else "classic"
    base_sg = 33 if layout == "mdl49" else 25

    def model_lod_blocks(model):
        meshes = model["meshes"]
        blocks = []
        for lod in range(max(mesh_lod_count(mesh) for mesh in meshes)):
            entries = []
            for mesh in meshes:
                mesh_flags = mesh.get("flags", 0)
                sg_size = 33 if (mesh_flags & 0x80) else base_sg
                sg_flags = mesh.get("sg_flags", 2 if sg_size == 33 else 0)
                corrupt = corrupt_lod is not None and lod == corrupt_lod
                if "strip_lods" in mesh:
                    strips = mesh["strip_lods"][lod] if lod < len(mesh["strip_lods"]) else []
                    vids = sorted({x for _flags, inds in strips for x in inds})
                    local = {orig: i for i, orig in enumerate(vids)}
                    if corrupt and vids:
                        vids[0] = 65535  # out of range for the mesh: bad LOD
                    group_strips = [(flags, [local[x] for x in inds]) for flags, inds in strips]
                    sgs = [(vids, group_strips, sg_size, sg_flags)]
                else:
                    tris = mesh["lods"][lod] if lod < len(mesh["lods"]) else []
                    groups = [tris]
                    if sg_split and len(tris) > 1:
                        groups = [tris[::2], tris[1::2]]
                    sgs = []
                    for gi, group_tris in enumerate(groups):
                        if not group_tris:
                            continue
                        vids = sorted({v for t in group_tris for v in t})
                        local = {orig: i for i, orig in enumerate(vids)}
                        if corrupt and gi == 0 and vids:
                            vids[0] = 65535
                        indices = [local[v] for t in group_tris for v in t]
                        sgs.append((vids, [(1, indices)], sg_size, sg_flags))
                entries.append((mesh_flags, sgs))
            blocks.append(entries)
        return blocks

    def bp_rest(bodypart):
        models_ = bodypart["models"]
        out = bytearray(8 * len(models_))
        for mi, model in enumerate(models_):
            mo = mi * 8
            lod_blocks = model_lod_blocks(model)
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
    struct.pack_into("<i", header, 20, global_lods)
    struct.pack_into("<ii", header, 28, len(parts), 36)
    out = bytearray(header)
    out.extend(b"\0" * (8 * len(parts)))
    for bpi, bodypart in enumerate(parts):
        rest_start = len(out)
        bpo = 36 + bpi * 8
        struct.pack_into("<ii", out, bpo, len(bodypart["models"]), rest_start - bpo)
        out.extend(bp_rest(bodypart))
    return bytes(out)


def add_fixture(fs, name, parts, version=44, use_fixups=False, layout=None, vtx_lods=None,
                sg_split=False, corrupt_lod=None, num_lods=None):
    if num_lods is None:
        num_lods = vtx_lods or max((mesh_lod_count(mesh) for bodypart in parts
                                    for model in bodypart["models"] for mesh in model["meshes"]),
                                   default=1)
    base = "models/test/" + name
    fs.add(base, build_mdl(version, parts), build_vvd(parts, num_lods, use_fixups),
           build_vtx(version, parts, layout=layout, vtx_lods=vtx_lods, sg_split=sg_split,
                     corrupt_lod=corrupt_lod))
    return base + ".mdl"


# --- Output checks ---------------------------------------------------------------------------------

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
            cr = (e1[1] * e2[2] - e1[2] * e2[1],
                  e1[2] * e2[0] - e1[0] * e2[2],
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


# --- Tests -----------------------------------------------------------------------------------------

def test_weapon_viewmodel():
    fs = MemoryFS()
    parts = [part("weapon", [
        box_mesh("weapon/barrel", (0.0, 0.0, 0.0, 1.2, 0.14, 0.14), 4, [4]),
        box_mesh("weapon/arms", (0.0, -0.1, -0.1, 0.35, 0.35, 0.25), 4, [4]),
    ])]
    path = add_fixture(fs, "v_weapon", parts, version=44)
    m = models.load_model(fs, path, 90)  # 384 tris -> QEM to 90
    total = validate_model(m, budget=90)
    check(m.lod == 0, "single-LOD viewmodel stays on LOD 0")
    check(total < 384, "viewmodel was decimated")
    check({mesh.material for mesh in m.meshes} == {"weapon/barrel", "weapon/arms"},
          "both weapon parts survived decimation")


def test_hl2_prop_embedded_lods():
    fs = MemoryFS()
    parts = [part("prop", [box_mesh("props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2, 1])])]
    path = add_fixture(fs, "hl2_crate", parts, version=44)
    m = models.load_model(fs, path, 100)  # LOD 0 is 192, LOD 1 is 48
    validate_model(m)
    check(m.lod == 1 and m.tris == 48, "HL2 prop picks the first embedded LOD within budget")
    m = models.load_model(fs, path, 20)  # LOD 1 is 48, LOD 2 is 12
    validate_model(m)
    check(m.lod == 2 and m.tris == 12, "HL2 prop picks the lower embedded LOD when needed")
    m = models.load_model(fs, path, 4)  # lowest embedded LOD (12) still over 1.5x budget
    total = validate_model(m, budget=4)
    check(m.lod == 2 and total < 12, "HL2 prop falls back to clean decimation when no LOD fits")


def test_portal2_prop_v49():
    fs = MemoryFS()
    meshes = [
        box_mesh("props/metal_box", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2]),
        quad_strip_mesh("props/glass", 2),
    ]
    parts = [part("prop", meshes)]
    path = add_fixture(fs, "p2_metal_box", parts, version=49, sg_split=True)

    vtx_data = fs.read(path[:-4] + ".dx90.vtx")
    vtx = models._open_vtx(vtx_data, 49)
    check(vtx is not None and vtx.sg_size == 33, "MDL v49 VTX uses 33-byte strip-group headers")
    lod1 = vtx.lod_meshes(0, 0, 1)
    # A 4-index STRIP_IS_TRISTRIP strip [0,1,2,3] becomes (0,1,2), (2,1,3) with alternating winding.
    check(lod1[1] == [(0, 1, 2), (2, 1, 3)], "triangle strip conversion keeps winding")

    m = models.load_model(fs, path, 60)  # LOD 1 is 48 + 2 = 50 tris
    validate_model(m)
    check(m.lod == 1 and m.tris == 50, "Portal 2 prop picks its fitting embedded LOD")
    check({mesh.material for mesh in m.meshes} == {"props/metal_box", "props/glass"},
          "Portal 2 prop keeps both materials")

    m = models.load_model(fs, path, 20)  # lowest LOD (50) still too big -> QEM to 20
    total = validate_model(m, budget=20)
    check(m.lod == 1 and total < 50, "Portal 2 prop low path decimates without tearing")

    # Layout mismatch: MDL version does not always match the actual VTX header width. Full-tree
    # validation must pick the layout that parses the multi-strip-group meshes.
    classic_path = add_fixture(fs, "p2_classic_headers", parts, version=49, layout="classic", sg_split=True)
    m = models.load_model(fs, classic_path, 60)
    validate_model(m)
    check(m.lod == 1 and m.tris == 50, "v49 model with classic 25-byte VTX headers falls back to 25")
    wide_path = add_fixture(fs, "v44_wide_headers", parts, version=44, layout="mdl49", sg_split=True)
    m = models.load_model(fs, wide_path, 60)
    validate_model(m)
    check(m.lod == 1 and m.tris == 50, "v44 model with MDL49 33-byte VTX headers is detected")


def test_ragdoll_fixups():
    fs = MemoryFS()
    torso = box_mesh("ragdoll/torso", (-0.4, -0.2, 0.0, 0.4, 0.8, 0.4), 4, [4, 2, 1], bone=1)
    legs = box_mesh("ragdoll/legs", (-0.3, -0.9, 0.0, 0.3, -0.1, 0.3), 4, [4, 2, 1], bone=2)
    parts = [part("torso", [torso]), part("legs", [legs])]
    path = add_fixture(fs, "ragdoll", parts, version=44, use_fixups=True)

    m = models.load_model(fs, path, 50)  # LOD 2: 12 + 12 = 24 tris
    validate_model(m)
    check(m.lod == 2 and m.tris == 24, "ragdoll picks its low embedded LOD")
    check(len(m.meshes) == 2, "ragdoll keeps both bodypart meshes")
    for mesh in m.meshes:
        if mesh.material == "ragdoll/torso":
            check(set(mesh.bones) == {1}, "torso keeps its bone weights after VVD fixups")
            check(all(-0.2 - 1e-5 <= v[6] <= 0.8 + 1e-5 for v in mesh.verts),
                  "torso vertices map to the torso vertex range")
        else:
            check(mesh.material == "ragdoll/legs", "unexpected ragdoll material")
            check(set(mesh.bones) == {2}, "legs keep their bone weights after VVD fixups")
            check(all(-0.9 - 1e-5 <= v[6] <= -0.1 + 1e-5 for v in mesh.verts),
                  "legs vertices map to the legs vertex range")

    m = models.load_model(fs, path, 10)  # LOD 2 (24) > 1.5 * 10 -> QEM to 10
    total = validate_model(m, budget=10)
    check(m.lod == 2 and total < 24, "ragdoll low path decimates cleanly with fixups")

    m = models.load_model(fs, path, 10 ** 6, force_lod=1)
    validate_model(m)
    check(m.lod == 1 and m.tris == 96, "force_lod still returns the requested valid LOD")


def test_lod_fallbacks():
    fs = MemoryFS()
    # The VTX header claims two LODs but the model has only LOD 0. The missing LOD must not be
    # read out of bounds or chosen as an empty mesh.
    single = [part("prop", [box_mesh("props/single", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4])])]
    path = add_fixture(fs, "missing_lod", single, version=44, vtx_lods=2)
    m = models.load_model(fs, path, 20)
    total = validate_model(m, budget=20)
    check(m.lod == 0 and total < 192, "missing embedded LOD falls back to LOD 0 and decimates")

    # LOD 1 has an out-of-range origMeshVertID. It must be rejected as corrupt and LOD 0 used.
    two = [part("prop", [box_mesh("props/two", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 1])])]
    path = add_fixture(fs, "corrupt_lod", two, version=44, corrupt_lod=1)
    m = models.load_model(fs, path, 20)
    total = validate_model(m, budget=20)
    check(m.lod == 0 and total < 192, "corrupt embedded LOD falls back to a valid LOD")

    # No usable geometry at all is a clean None, not a crash or partial mesh.
    check(models.load_model(fs, "models/test/missing.mdl", 20) is None, "missing model returns None")


def test_low_detail_root_lod():
    fs = MemoryFS()
    parts = [part("prop", [box_mesh("props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2, 1])])]
    path = add_fixture(fs, "low_detail", parts, version=44)
    m = models.load_model(fs, path, 100, root_lod=2)
    validate_model(m)
    check(m.lod == 2 and m.tris == 12, "low detail starts from LOD 2 like Model Detail: Low")
    m = models.load_model(fs, path, 100, root_lod=1)
    validate_model(m)
    check(m.lod == 1 and m.tris == 48, "root_lod 1 starts from LOD 1")
    m = models.load_model(fs, path, 100, root_lod=9)
    validate_model(m)
    check(m.lod == 2 and m.tris == 12, "root_lod past the last LOD uses the coarsest LOD")
    m = models.load_model(fs, path, 6, root_lod=2)
    total = validate_model(m, budget=6)
    check(total < 12, "low detail still simplifies past its triangle budget")
    single = [part("prop", [box_mesh("props/single", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4])])]
    path = add_fixture(fs, "low_single", single, version=44)
    m = models.load_model(fs, path, 60, root_lod=2)
    total = validate_model(m, budget=60)
    check(m.lod == 0 and total < 192, "low detail simplifies a single-LOD model to its budget")


def test_qem_optimal_placement_and_seams():
    def curved_mesh(n, bone_split=False):
        verts, grid = [], []
        for j in range(n + 1):
            row = []
            for i in range(n + 1):
                x = -50 + 100 * i / n
                y = -50 + 100 * j / n
                z = 12 * math.cos(x * 0.05) * math.cos(y * 0.05) + 4 * math.sin(x * 0.11)
                bone = 1 if bone_split and i < n // 2 else 0
                row.append(len(verts))
                verts.append((x, y, z, i / n, j / n, 0.0, 0.0, 1.0, bone))
            grid.append(row)
        tris = []
        for j in range(n):
            for i in range(n):
                a, b = grid[j][i], grid[j][i + 1]
                c, d = grid[j + 1][i], grid[j + 1][i + 1]
                tris += [(a, c, b), (b, c, d)]
        return {"material": "test/curved", "verts": verts, "lods": [tris]}

    fs = MemoryFS()
    curved = curved_mesh(12)
    path = add_fixture(fs, "curved_qem", [part("body", [curved])], version=44)
    orig = [v[:3] for v in curved["verts"]]
    m = models.load_model(fs, path, 160)
    total = validate_model(m, budget=160)
    moved = [v[5:8] for mesh in m.meshes for v in mesh.verts
             if min(sum((v[5 + k] - q[k]) ** 2 for k in range(3)) for q in orig) > 1e-6]
    check(moved, "QEM places collapsed vertices at the optimal point, not only at endpoints")
    check(total <= 160, "curved mesh decimates to its budget")

    # Rigid-skinning boundary: vertices on different bones stay apart while decimating.
    split = curved_mesh(12, bone_split=True)
    path = add_fixture(fs, "curved_bones", [part("body", [split])], version=44)
    m = models.load_model(fs, path, 160)
    validate_model(m, budget=160)
    mesh = m.meshes[0]
    check(set(mesh.bones) == {0, 1}, "both sides of the bone seam survive")
    cross = [math.dist(mesh.verts[a][5:], mesh.verts[b][5:])
             for tri in mesh.tris for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))
             if mesh.bones[a] != mesh.bones[b]]
    check(cross and min(cross) > 1.0, "QEM does not collapse edges across a bone seam")


def test_low_detail_viewmodel_and_vehicle():
    from bspconv import props, viewmodels

    check(viewmodels.LOW_DETAIL_MAX_TRIS >= 300, "low view models keep a useful triangle budget")
    check(viewmodels.LOW_DETAIL_ROOT_LOD == 1, "low view models start at LOD 1")
    check(props.LOW_VEHICLE_MAX_TRIS >= 300, "low vehicles keep a useful triangle budget")
    check(props.LOW_VEHICLE_ROOT_LOD == 1, "low vehicles start at LOD 1")
    check(props._is_vehicle("models/buggy.mdl", 0), "the Jeep uses the vehicle low path")
    check(props._is_vehicle("models/props_vehicles/car002a_physics.mdl", 0),
          "props_vehicles models use the vehicle low path")
    check(props._is_vehicle("props_vehicles/car002a_physics.mdl", 0),
          "relative props_vehicles paths use the vehicle low path")

    # A vehicle is many separate meshes (body and wheels). QEM must keep every part, instead of
    # welding touching parts together and collapsing a whole wheel away.
    boxes = [
        ("vehicle/body", (-1.0, -2.0, 0.5, 1.0, 2.0, 1.2)),
        ("vehicle/wheel_fl", (-1.1, -1.6, 0.0, -0.7, -1.0, 0.6)),
        ("vehicle/wheel_fr", (0.7, -1.6, 0.0, 1.1, -1.0, 0.6)),
        ("vehicle/wheel_rl", (-1.1, 1.0, 0.0, -0.7, 1.6, 0.6)),
        ("vehicle/wheel_rr", (0.7, 1.0, 0.0, 1.1, 1.6, 0.6)),
    ]
    fs = MemoryFS()
    meshes = [box_mesh(material, bounds, 4, [4]) for material, bounds in boxes]
    path = add_fixture(fs, "vehicle", [part("vehicle", meshes)], version=44)
    m = models.load_model(fs, path, 300, root_lod=viewmodels.LOW_DETAIL_ROOT_LOD)
    total = validate_model(m, budget=300)
    check(m.lod == 0 and total <= 300, "low vehicle decimates to its budget")
    check(len(m.meshes) == len(meshes), "every vehicle part survives low-detail decimation")
    for mesh, (_material, bounds) in zip(m.meshes, boxes):
        check(mesh.tris, "a vehicle part was collapsed away")
        center = [(bounds[k] + bounds[k + 3]) * 0.5 for k in range(3)]
        pts = [v[5:8] for v in mesh.verts]
        got = [sum(p[k] for p in pts) / len(pts) for k in range(3)]
        check(max(abs(got[k] - center[k]) for k in range(3)) < 0.75,
              "a vehicle part stayed in its own place")


def test_shared_viewmodel_budget():
    from bspconv import viewmodels

    check(viewmodels.viewmodel_weapon_budget(480) == 288, "weapon takes 60% of the shared budget")
    check(viewmodels.viewmodel_weapon_budget(480) + (480 - viewmodels.viewmodel_weapon_budget(480)) == 480,
          "the weapon and arms share one 480-triangle limit")

    fs = MemoryFS()
    # A large weapon and arms: strict decimation must stop the pair at 480, not 60% + 40%.
    weapon = add_fixture(fs, "vm_weapon_big",
                         [part("w", [box_mesh("weapon/body", (0, 0, 0, 1.2, 0.2, 0.2), 8, [8])])], version=44)
    arms = add_fixture(fs, "vm_arms",
                       [part("a", [box_mesh("arms/sleeve", (0, -0.1, -0.1, 0.4, 0.3, 0.2), 4, [4])])], version=44)
    w, a = viewmodels.load_viewmodel_parts(fs, weapon, arms, 480)
    check(w is not None and a is not None, "weapon and arms both load")
    check(w.tris + a.tris <= 480, f"shared view-model pair {w.tris + a.tris} exceeds 480")
    validate_model(w, budget=viewmodels.viewmodel_weapon_budget(480))
    validate_model(a, budget=480 - w.tris)

    # A small weapon leaves its unused budget to the arms instead of capping them at 40%.
    small_weapon = add_fixture(fs, "vm_weapon_small",
                               [part("w", [box_mesh("weapon/body", (0, 0, 0, 1.2, 0.2, 0.2), 2, [2])])], version=44)
    big_arms = add_fixture(fs, "vm_arms_big",
                           [part("a", [box_mesh("arms/sleeve", (0, -0.1, -0.1, 0.4, 0.3, 0.2), 8, [8])])], version=44)
    w, a = viewmodels.load_viewmodel_parts(fs, small_weapon, big_arms, 480)
    check(w is not None and a is not None, "small weapon and big arms both load")
    check(w.tris + a.tris <= 480, "small weapon + arms stay within the shared limit")
    check(a.tris > 300, "arms use the weapon's leftover shared budget")


def test_creator_flag_and_toolgun_budget():
    from bspconv import props

    prop_list = props.read_prop_list(os.path.join(TOOLS, "props.txt"))
    creators = [(mdl, label) for mdl, label, _shape, flags in prop_list if flags & props.MODEL_CREATOR]
    check(creators and creators[0][0].endswith("cube1x1x1.mdl"), "props.txt maps a Creator prop")
    check(props.MODEL_CREATOR == 0x1000 and (props.MODEL_CREATOR & 0xFFF) == 0,
          "creator flag uses a free PPAK model flag bit")

    # A toolgun-like model: a large body plus a small, very dense spool. The spool has as many
    # triangles as the body, but it must get a small share of the 288-triangle weapon budget.
    def grid_patch(material, x0, y0, x1, y1, z, amp, n=12):
        verts, rows = [], []
        for j in range(n + 1):
            row = []
            for i in range(n + 1):
                row.append(len(verts))
                px, py = x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * j / n
                pz = z + amp * math.cos((px - x0) * 8.0) * math.cos((py - y0) * 8.0)
                verts.append((px, py, pz, i / n, j / n, 0.0, 0.0, 1.0, 0))
            rows.append(row)
        tris = []
        for j in range(n):
            for i in range(n):
                a, b = rows[j][i], rows[j][i + 1]
                c, d = rows[j + 1][i], rows[j + 1][i + 1]
                tris += [(a, c, b), (b, c, d)]
        return {"material": material, "verts": verts, "lods": [tris]}

    fs = MemoryFS()
    meshes = [
        grid_patch("toolgun/body", -0.5, -0.125, 0.5, 0.125, 0.0, 0.012),
        grid_patch("toolgun/spool", 0.05, 0.05, 0.15, 0.15, 0.3, 0.003),
    ]
    path = add_fixture(fs, "toolgun", [part("toolgun", meshes)], version=44)
    budget = 288
    m = models.load_model(fs, path, budget, root_lod=1)
    total = validate_model(m, budget=budget)
    tris = {mesh.material: len(mesh.tris) for mesh in m.meshes}
    check(tris.get("toolgun/body", 0) >= 200, f"toolgun body starved: {tris}")
    check(tris.get("toolgun/spool", 999) <= 60, f"toolgun spool took too many triangles: {tris}")
    check(total <= budget and total > 0, "toolgun stays within its budget")


def main():
    tests = [
        test_weapon_viewmodel,
        test_shared_viewmodel_budget,
        test_creator_flag_and_toolgun_budget,
        test_hl2_prop_embedded_lods,
        test_portal2_prop_v49,
        test_ragdoll_fixups,
        test_lod_fallbacks,
        test_low_detail_root_lod,
        test_qem_optimal_placement_and_seams,
        test_low_detail_viewmodel_and_vehicle,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} model tests passed")


if __name__ == "__main__":
    main()
