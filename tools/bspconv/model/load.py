"""Strict studio model loading: MDL/VVD/VTX -> validated canonical LOD meshes.

Uses the strict readers in bspconv.source. Every LOD of every selected model is built
as canonical meshes and validated before it can be chosen: table lengths, vertex ranges,
finite values and index bounds. Recoverable real-model defects (zero-area or duplicate
triangles and zero corner normals) are cleaned or repaired before validation. A broken
LOD is rejected as a whole; the loader falls back to another valid LOD (LOD 0 is always
checked first) and finally to topology-safe simplification.
"""

import math
import re

from ..source.studio import SourceFormatError, read_mdl, read_vtx, read_vvd
from .adapt import to_studio_model
from .mesh import (CanonicalMesh, Corner, MeshValidationError, normalize_weights, sanitize_mesh,
                   validate_mesh, validate_model_meshes)
from .simplify import simplify_model
from .topology import HalfEdgeTopology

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


def _phy_surfaceprop(phy):
    sp = re.findall(rb'"surfaceprop"\s*"([^"]+)"', phy or b"")
    return sp[0].decode("latin-1") if sp else None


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
    dots = [sum(p[2 + k] * fwd[k] for k in range(3)) for p in mesh.positions]
    s = eye.iris_scale * 0.5
    for corner in mesh.corners:
        p = mesh.positions[corner.position]
        d = [p[k] - org[k] for k in range(3)]
        if dots[corner.position] < -0.2:
            u, t = 0.02, 0.02
        else:
            u = 0.5 - s * sum(d[k] * right[k] for k in range(3))
            t = 0.5 - s * sum(d[k] * up[k] for k in range(3))
            u, t = min(0.98, max(0.02, u)), min(0.98, max(0.02, t))
        corner.uv = (float(u), float(t))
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


def _lod_canonical(fs, mdl, vvd, vtx, selected, lod, skin, mdl_path):
    """Builds and validates every canonical mesh of one LOD. Returns (meshes, total, None)
    or (None, 0, reason)."""
    try:
        layout = vvd.layout_for_lod(mdl, lod)
    except SourceFormatError as exc:
        return None, 0, str(exc)
    meshes = []
    for bp_i, sub, model in selected:
        group_name = mdl.bodyparts[bp_i].name.lower()
        try:
            vtx_meshes = vtx.lod_meshes(bp_i, sub, lod)
        except SourceFormatError as exc:
            return None, 0, str(exc)
        if len(vtx_meshes) != len(model.meshes):
            return None, 0, (
                f"{mdl_path}: LOD {lod} body part {bp_i} sub-model {sub} has "
                f"{len(vtx_meshes)} VTX meshes, MDL has {len(model.meshes)}")
        for k, mesh_def in enumerate(model.meshes):
            tris = vtx_meshes[k]
            if not tris:
                continue
            layout_key = (bp_i, sub, k)
            if layout_key not in layout.ranges:
                return None, 0, f"{mdl_path}: LOD {lod} mesh {layout_key} is missing from the vertex layout"
            offset, count = layout.ranges[layout_key]
            if count == 0:
                return None, 0, f"{mdl_path}: LOD {lod} mesh {layout_key} has triangles but no vertices"
            tex_name = mdl.texture_name(mesh_def, skin)
            material = _resolve_material(fs, mdl.cdmaterials, tex_name)
            cmesh = CanonicalMesh(material, body_part=group_name, lod=lod)
            pos_map = {}

            def position_id(p):
                key = (round(p[0], 3), round(p[1], 3), round(p[2], 3))
                pi = pos_map.get(key)
                if pi is None:
                    pi = pos_map[key] = len(cmesh.positions)
                    cmesh.positions.append((float(p[0]), float(p[1]), float(p[2])))
                return pi

            try:
                for tri in tris:
                    cids = []
                    for vid in tri:
                        if not 0 <= vid < count:
                            raise SourceFormatError(
                                f"{mdl_path}: LOD {lod} mesh {layout_key} vertex id {vid} "
                                f"is outside its {count}-vertex range")
                        vertex = vvd.vertex(layout, layout_key, vid)
                        p, n, uv = vertex.pos, vertex.normal, vertex.uv
                        if not all(math.isfinite(x) for x in p + n + uv):
                            raise SourceFormatError(
                                f"{mdl_path}: LOD {lod} mesh {layout_key} has a non-finite vertex")
                        weights = normalize_weights(zip(vertex.bones, vertex.weights))
                        pi = position_id(p)
                        cids.append(len(cmesh.corners))
                        cmesh.corners.append(Corner(pi, tuple(float(x) for x in n),
                                                    tuple(float(x) for x in uv), weights, None, vid))
                    cmesh.triangles.append(tuple(cids))
            except (SourceFormatError, MeshValidationError) as exc:
                return None, 0, str(exc)
            try:
                dropped = sanitize_mesh(cmesh)
            except MeshValidationError as exc:
                return None, 0, f"{mdl_path}: LOD {lod} mesh {layout_key}: {exc}"
            if not cmesh.triangles:
                continue
            if dropped:
                cmesh.meta["dropped_triangles"] = dropped
            if mesh_def.material_type == 1 and 0 <= mesh_def.material_param < len(model.eyes):
                try:
                    _project_eyeball(mdl, model.eyes[mesh_def.material_param], cmesh)
                except (ValueError, IndexError, TypeError):
                    pass
            cmesh.meta.update({"mdl_ofs": mesh_def.offset, "key": (bp_i, k)})
            try:
                validate_mesh(cmesh)
            except MeshValidationError as exc:
                return None, 0, f"{mdl_path}: LOD {lod} mesh {layout_key}: {exc}"
            cmesh.bone_groups = HalfEdgeTopology(cmesh).bone_groups()
            meshes.append(cmesh)

    if not meshes:
        return None, 0, f"{mdl_path}: LOD {lod}: no usable triangles after removing bad triangles"
    seen = set()
    unique = []
    for cmesh in meshes:
        sig = (cmesh.material, tuple(cmesh.positions),
               tuple((c.position, c.normal, c.uv, c.weights) for c in cmesh.corners),
               tuple(cmesh.triangles))
        if sig not in seen:
            seen.add(sig)
            unique.append(cmesh)
    try:
        stats = validate_model_meshes(unique)
    except MeshValidationError as exc:
        return None, 0, f"{mdl_path}: LOD {lod}: {exc}"
    return unique, stats["triangles"], None


def _build_candidates(fs, mdl_path, skin, bodygroups):
    prepared = _prepare(fs, mdl_path, bodygroups)
    if prepared is None:
        return None
    mdl, vvd, vtx, selected, phy = prepared
    candidates = {}
    reasons = []
    for lod in range(vtx.num_lods):
        meshes, total, why = _lod_canonical(fs, mdl, vvd, vtx, selected, lod, skin, mdl_path)
        if meshes is None:
            reasons.append(why)
        else:
            candidates[lod] = (meshes, total)
    return mdl, vtx, phy, candidates, reasons


def _no_lod_error(mdl_path, reasons):
    detail = "; ".join(reasons[:3]) if reasons else "no LODs"
    return SourceFormatError(f"{mdl_path}: no valid LOD ({detail})")


def load_canonical_lods(fs, mdl_path, skin=0, bodygroups=None):
    """Returns {lod index: [undecimated CanonicalMesh]} for every fully valid authored LOD."""
    built = _build_candidates(fs, mdl_path, skin, bodygroups)
    if built is None:
        return {}
    _mdl, _vtx, _phy, candidates, reasons = built
    if not candidates:
        raise _no_lod_error(mdl_path, reasons)
    return {lod: candidates[lod][0] for lod in sorted(candidates)}


def load_canonical(fs, mdl_path, max_tris, skin=0, decimate=True, bodygroups=None, force_lod=None,
                   root_lod=0, strict=False, prefer_detail=False):
    """Loads and simplifies canonical meshes. Returns (meshes, SimplifyReport | None, info)
    or None when the model files are missing or a forced LOD is not valid.

    prefer_detail: close-up models (first-person weapons) use the most detailed authored LOD
    that fits the budget when it fills at least two thirds of it. Otherwise they simplify the
    nearest LOD above the budget to the budget, even if it is finer than root_lod, so parts
    are not lost to a far-distance LOD."""
    built = _build_candidates(fs, mdl_path, skin, bodygroups)
    if built is None:
        return None
    mdl, vtx, phy, candidates, reasons = built
    if not candidates:
        raise _no_lod_error(mdl_path, reasons)
    valid_lods = sorted(candidates)
    report = None
    if force_lod is not None:
        if force_lod not in candidates:
            return None
        chosen = force_lod
    elif prefer_detail:
        # A first-person weapon must keep its parts. Use the most detailed LOD that fits when
        # it fills at least two thirds of the budget. Otherwise simplify the nearest LOD that
        # is still above the budget; do not drop to a tiny far-distance LOD, even when
        # root_lod would skip a more detailed LOD.
        fitting = [lod for lod in valid_lods if candidates[lod][1] <= max_tris]
        if fitting and candidates[fitting[0]][1] * 3 >= max_tris * 2:
            chosen = fitting[0]
        else:
            richer = [lod for lod in valid_lods if candidates[lod][1] > max_tris]
            if richer:
                chosen = min(richer, key=lambda lod: (candidates[lod][1], lod))
            else:
                chosen = fitting[0]
    else:
        start = max(0, min(int(root_lod), max(valid_lods)))
        pool = [lod for lod in valid_lods if lod >= start]
        fitting = [lod for lod in pool if candidates[lod][1] <= max_tris]
        if fitting:
            chosen = fitting[0]
        else:
            chosen = min(pool, key=lambda lod: (candidates[lod][1], lod))
    if force_lod is None:
        total = candidates[chosen][1]
        limit = max_tris * (1.0 if (strict or root_lod > 0 or prefer_detail) else 1.5)
        if decimate and total > limit:
            report = simplify_model(candidates[chosen][0], max_tris)
    meshes, _total = candidates[chosen]
    info = {
        "path": mdl_path,
        "lod": chosen,
        "num_lods": vtx.num_lods,
        "mass": _phy_mass(phy),
        "surfaceprop": _phy_surfaceprop(phy) or mdl.surfaceprop,
        "mdl": mdl,
    }
    return meshes, report, info


def load_model_lods(fs, mdl_path, skin=0, bodygroups=None):
    """Returns {lod index: undecimated StudioModel} for every fully valid authored LOD."""
    built = _build_candidates(fs, mdl_path, skin, bodygroups)
    if built is None:
        return {}
    mdl, vtx, phy, candidates, reasons = built
    if not candidates:
        raise _no_lod_error(mdl_path, reasons)
    surfaceprop = _phy_surfaceprop(phy) or mdl.surfaceprop
    mass = _phy_mass(phy)
    out = {}
    for lod in sorted(candidates):
        m = to_studio_model(candidates[lod][0], mdl_path)
        if not m.meshes:
            continue
        from ..models import _fix_winding
        _fix_winding(m)
        m.lod = lod
        m.num_lods = vtx.num_lods
        m.mass = mass
        m.surfaceprop = surfaceprop
        out[lod] = m
    return out


def load_model(fs, mdl_path, max_tris, skin=0, decimate=True, bodygroups=None, force_lod=None, root_lod=0,
               strict=False, prefer_detail=False):
    """Strict replacement for the old models.load_model with the same call contract."""
    result = load_canonical(fs, mdl_path, max_tris, skin=skin, decimate=decimate,
                            bodygroups=bodygroups, force_lod=force_lod, root_lod=root_lod, strict=strict,
                            prefer_detail=prefer_detail)
    if result is None:
        return None
    meshes, report, info = result
    m = to_studio_model(meshes, mdl_path)
    m.lod = info["lod"]
    m.num_lods = info["num_lods"]
    m.mass = info["mass"]
    m.surfaceprop = info["surfaceprop"]
    m.simplify_report = report
    from ..models import _fix_winding
    _fix_winding(m)
    return m
