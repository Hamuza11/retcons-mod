"""Strict studio model loading: MDL/VVD/VTX -> validated LOD -> ModelMesh list.

Uses the strict readers in bspconv.source. Every LOD of every selected model is validated
before it can be chosen: table lengths, vertex ranges, finite values, index bounds and
triangle validity. A broken LOD is rejected as a whole; the loader falls back to another
valid LOD (LOD 0 is always checked first) and finally to checked simplification.
"""

import math
import re

from ..source.studio import SourceFormatError, read_mdl, read_vtx, read_vvd

VTX_EXTENSIONS = (".dx90.vtx", ".dx80.vtx", ".sw.vtx", ".vtx")


def _load_vtx_bytes(fs, base):
    for ext in VTX_EXTENSIONS:
        data = fs.read(base + ext)
        if data:
            return data, base + ext
    return None, None


def _phy_mass(phy):
    if not phy:
        return None
    masses = re.findall(rb'"mass"\s*"([0-9.]+)"', phy)
    if not masses:
        return None
    try:
        return sum(float(m) for m in masses)
    except ValueError:
        return None


def _resolve_material(fs, cdmats, name):
    name = name.replace("\\", "/").lower()
    for cd in cdmats or [""]:
        cd = re.sub(r"/+", "/", cd.replace("\\", "/").lower()).lstrip("/")
        if cd and not cd.endswith("/"):
            cd += "/"
        path = f"{cd}{name}"
        if fs.read(f"materials/{path}.vmt") is not None:
            return path
    return name


def _bone_to_model(bone):
    m = bone.pose_to_bone
    rot = [[m[r][c] for r in range(3)] for c in range(3)]
    org = [-sum(m[r][c] * m[r][3] for r in range(3)) for c in range(3)]
    return rot, org


def _project_eyeball(mdl, eye, mesh):
    if not 0 <= eye.bone < len(mdl.bones):
        return
    rot, ofs = _bone_to_model(mdl.bones[eye.bone])
    tr = lambda v: [sum(rot[i][k] * v[k] for k in range(3)) for i in range(3)]
    org = [a + b for a, b in zip(tr(eye.origin), ofs)]
    up, fwd = tr(eye.up), tr(eye.forward)
    right = [fwd[1] * up[2] - fwd[2] * up[1], fwd[2] * up[0] - fwd[0] * up[2],
             fwd[0] * up[1] - fwd[1] * up[0]]
    ln = max(1e-6, sum(c * c for c in right) ** 0.5)
    right = [c / ln for c in right]
    up = [right[1] * fwd[2] - right[2] * fwd[1], right[2] * fwd[0] - right[0] * fwd[2],
          right[0] * fwd[1] - right[1] * fwd[0]]
    if sum((org[k] - ofs[k]) * fwd[k] for k in range(3)) < 0:
        fwd = [-c for c in fwd]
    dots = [sum(v[2 + k] * fwd[k] for k in range(3)) for v in mesh.verts]
    s = eye.iris_scale * 0.5
    for i, v in enumerate(mesh.verts):
        d = [v[5 + k] - org[k] for k in range(3)]
        if dots[i] < -0.2:
            u, t = 0.02, 0.02
        else:
            u = 0.5 - s * sum(d[k] * right[k] for k in range(3))
            t = 0.5 - s * sum(d[k] * up[k] for k in range(3))
            u, t = min(0.98, max(0.02, u)), min(0.98, max(0.02, t))
        mesh.verts[i] = (u, t) + tuple(v[2:])
    mesh.material = "eye:" + mesh.material


def _prepare(fs, mdl_path, bodygroups):
    """Reads and checks the files once. Returns (mdl, vvd, vtx, selected, phy bytes) or None."""
    mdl_data = fs.read(mdl_path)
    if mdl_data is None:
        return None
    base = mdl_path[:-4]
    vvd_data = fs.read(base + ".vvd")
    if vvd_data is None:
        return None
    vtx_data, vtx_path = _load_vtx_bytes(fs, base)
    if vtx_data is None:
        return None
    mdl = read_mdl(mdl_data, mdl_path)
    vvd = read_vvd(vvd_data, base + ".vvd", checksum=mdl.checksum, num_bones=len(mdl.bones))
    vtx = read_vtx(vtx_data, vtx_path, mdl_version=mdl.version, checksum=mdl.checksum)
    selected = []
    for bp in mdl.bodyparts:
        if bp.num_models <= 0:
            continue
        sub = 0
        name = bp.name.lower()
        for prefix, index in (bodygroups or {}).items():
            if name.startswith(prefix):
                sub = index
                break
        if not 0 <= sub < bp.num_models:
            sub = 0
        selected.append((bp.index, sub, bp.models[sub]))
    if not selected:
        raise SourceFormatError(f"{mdl_path}: model has no selectable body part")
    return mdl, vvd, vtx, selected, fs.read(base + ".phy")


def _candidate_lods(mdl, vvd, vtx, selected):
    """{lod: (layout, chunks, triangle count)} for every fully valid LOD."""
    candidates = {}
    reasons = []
    for lod in range(vtx.num_lods):
        try:
            layout = vvd.layout_for_lod(mdl, lod)
        except SourceFormatError as exc:
            reasons.append(str(exc))
            continue
        chunks = []
        total = 0
        ok = True
        why = None
        for bp_i, sub, model in selected:
            try:
                vtx_meshes = vtx.lod_meshes(bp_i, sub, lod)
            except SourceFormatError as exc:
                ok = False
                why = str(exc)
                break
            if len(vtx_meshes) != len(model.meshes):
                ok = False
                why = f"{mdl.path}: LOD {lod} body part {bp_i} sub-model {sub} has {len(vtx_meshes)} VTX meshes, MDL has {len(model.meshes)}"
                break
            bp_chunks = []
            for k, mesh_def in enumerate(model.meshes):
                tris = vtx_meshes[k]
                if not tris:
                    bp_chunks.append(None)
                    continue
                key = (bp_i, sub, k)
                if key not in layout.ranges:
                    ok = False
                    why = f"{mdl.path}: LOD {lod} mesh {key} is missing from the vertex layout"
                    break
                offset, count = layout.ranges[key]
                if count == 0:
                    ok = False
                    why = f"{mdl.path}: LOD {lod} mesh {key} has triangles but no vertices"
                    break
                try:
                    for tri in tris:
                        for vid in tri:
                            if not 0 <= vid < count:
                                raise SourceFormatError(
                                    f"{mdl.path}: LOD {lod} mesh {key} vertex id {vid} is outside its {count}-vertex range")
                    layout_vertices = {}
                    for vi in {v for t in tris for v in t}:
                        vertex = vvd.vertex(layout, key, vi)
                        p, n = vertex.pos, vertex.normal
                        if not all(math.isfinite(x) for x in p + n + vertex.uv):
                            raise SourceFormatError(f"{mdl.path}: LOD {lod} mesh {key} has a non-finite vertex")
                        layout_vertices[vi] = vertex
                except SourceFormatError as exc:
                    ok = False
                    why = str(exc)
                    break
                bp_chunks.append((k, tris, layout_vertices))
                total += len(tris)
            if not ok:
                break
            chunks.append(bp_chunks)
        if ok and total > 0:
            candidates[lod] = (layout, chunks, total)
        elif ok:
            reasons.append(f"{mdl.path}: LOD {lod} has no triangles")
        elif why:
            reasons.append(why)
    return candidates, reasons


def _build_model(mdl, vvd, layout, chunks, selected, skin, fs, mdl_path):
    from ..models import ModelMesh, StudioModel

    m = StudioModel(mdl_path)
    for (bp_i, sub, model), bp_chunks in zip(selected, chunks):
        group_name = mdl.bodyparts[bp_i].name.lower()
        for item in bp_chunks:
            if item is None:
                continue
            k, tris, layout_vertices = item
            mesh_def = model.meshes[k]
            tex_name = mdl.texture_name(mesh_def, skin)
            mesh = ModelMesh(_resolve_material(fs, mdl.cdmaterials, tex_name))
            mesh.group = group_name
            mesh.mdl_ofs = mesh_def.offset
            mesh.key = (bp_i, k)
            remap = {}
            for tri in tris:
                out = []
                for vid in tri:
                    li = remap.get(vid)
                    if li is None:
                        vertex = layout_vertices[vid]
                        li = remap[vid] = len(mesh.verts)
                        u, v = vertex.uv
                        nx, ny, nz = vertex.normal
                        x, y, z = vertex.pos
                        bi = max(range(3), key=lambda j: (vertex.weights[j], -j))
                        mesh.verts.append((u, v, nx, ny, nz, x, y, z))
                        mesh.bones.append(vertex.bones[bi])
                        mesh.src.append(vid)
                    out.append(li)
                if len(set(out)) == 3:
                    mesh.tris.append(tuple(out))
            if mesh_def.material_type == 1 and 0 <= mesh_def.material_param < len(model.eyes) and mesh.verts:
                try:
                    _project_eyeball(mdl, model.eyes[mesh_def.material_param], mesh)
                except (ValueError, IndexError, TypeError):
                    pass
            if mesh.tris:
                m.meshes.append(mesh)
    # A mesh drawn twice (some ports put the whole body in two body parts) only costs triangles
    seen = set()
    unique = []
    for mesh in m.meshes:
        sig = (mesh.material, tuple(mesh.tris), tuple(v[5:8] for v in mesh.verts))
        if sig not in seen:
            seen.add(sig)
            unique.append(mesh)
    m.meshes = unique
    m.tris = sum(len(mesh.tris) for mesh in m.meshes)
    if not m.meshes:
        return None
    pts = [v[5:8] for mesh in m.meshes for v in mesh.verts]
    m.mins = tuple(min(p[k] for p in pts) for k in range(3))
    m.maxs = tuple(max(p[k] for p in pts) for k in range(3))
    return m


def load_model_lods(fs, mdl_path, skin=0, bodygroups=None):
    """Returns {lod index: undecimated StudioModel} for every fully valid authored LOD."""
    prepared = _prepare(fs, mdl_path, bodygroups)
    if prepared is None:
        return {}
    mdl, vvd, vtx, selected, phy = prepared
    candidates, reasons = _candidate_lods(mdl, vvd, vtx, selected)
    if not candidates:
        detail = "; ".join(reasons[:3]) if reasons else "no LODs"
        raise SourceFormatError(f"{mdl_path}: no valid LOD ({detail})")
    out = {}
    for lod in sorted(candidates):
        layout, chunks, _total = candidates[lod]
        m = _build_model(mdl, vvd, layout, chunks, selected, skin, fs, mdl_path)
        if m is None:
            continue
        from ..models import _fix_winding
        _fix_winding(m)
        m.lod = lod
        m.num_lods = vtx.num_lods
        m.mass = _phy_mass(phy)
        sp = re.findall(rb'"surfaceprop"\s*"([^"]+)"', phy or b"")
        m.surfaceprop = sp[0].decode("latin-1") if sp else mdl.surfaceprop
        out[lod] = m
    return out


def load_model(fs, mdl_path, max_tris, skin=0, decimate=True, bodygroups=None, force_lod=None, root_lod=0,
               strict=False):
    """Strict replacement for the old models.load_model with the same call contract."""
    prepared = _prepare(fs, mdl_path, bodygroups)
    if prepared is None:
        return None
    mdl, vvd, vtx, selected, phy = prepared
    candidates, reasons = _candidate_lods(mdl, vvd, vtx, selected)
    if not candidates:
        detail = "; ".join(reasons[:3]) if reasons else "no LODs"
        raise SourceFormatError(f"{mdl_path}: no valid LOD ({detail})")
    valid_lods = sorted(candidates)
    if force_lod is not None:
        if force_lod not in candidates:
            return None
        chosen = force_lod
        decimate = False
    else:
        start = max(0, min(int(root_lod), max(valid_lods)))
        fitting = [lod for lod in valid_lods if lod >= start and candidates[lod][2] <= max_tris]
        if fitting:
            chosen = fitting[0]
        else:
            chosen = min(valid_lods, key=lambda lod: (candidates[lod][2], lod))
    layout, chunks, _total = candidates[chosen]
    m = _build_model(mdl, vvd, layout, chunks, selected, skin, fs, mdl_path)
    if m is None:
        return None
    m.lod = chosen
    m.num_lods = vtx.num_lods
    from ..models import _decimate, _fix_winding
    m.mass = _phy_mass(phy)
    sp = re.findall(rb'"surfaceprop"\s*"([^"]+)"', phy or b"")
    m.surfaceprop = sp[0].decode("latin-1") if sp else mdl.surfaceprop
    if m.tris > max_tris * (1.0 if (strict or root_lod > 0) else 1.5) and decimate:
        _decimate(m, max_tris)
    _fix_winding(m)
    return m
