"""Adapters between the canonical mesh and the legacy StudioModel/ModelMesh output contract."""

from .mesh import CanonicalMesh, Corner, dominant_bone
from .topology import HalfEdgeTopology


def to_studio_model(meshes, path):
    """Builds the legacy rigid-skin StudioModel from canonical meshes.

    Each output vertex follows the corner's dominant bone; the legacy PVMD/PNPC/PPAK
    formats are still rigid for now, while the canonical mesh keeps all weights.
    """
    from ..models import ModelMesh, StudioModel

    out = StudioModel(path)
    for cm in meshes:
        if not cm.triangles:
            continue
        mm = ModelMesh(cm.material)
        mm.group = cm.body_part
        mm.mdl_ofs = cm.meta.get("mdl_ofs")
        mm.key = cm.meta.get("key")
        if cm.meta.get("is_arms"):
            mm.is_arms = True
        remap = {}
        for tri in cm.triangles:
            out_tri = []
            for ci in tri:
                corner = cm.corners[ci]
                p = cm.positions[corner.position]
                bone = dominant_bone(corner.weights)
                key = (corner.src, corner.position, corner.normal, corner.uv, bone)
                li = remap.get(key)
                if li is None:
                    li = remap[key] = len(mm.verts)
                    mm.verts.append((corner.uv[0], corner.uv[1], corner.normal[0], corner.normal[1],
                                     corner.normal[2], p[0], p[1], p[2]))
                    mm.bones.append(bone)
                    mm.src.append(corner.src)
                out_tri.append(li)
            if len(set(out_tri)) == 3:
                mm.tris.append(tuple(out_tri))
        if mm.tris:
            out.meshes.append(mm)
    out.tris = sum(len(mesh.tris) for mesh in out.meshes)
    pts = [v[5:8] for mesh in out.meshes for v in mesh.verts]
    if pts:
        out.mins = tuple(min(p[k] for p in pts) for k in range(3))
        out.maxs = tuple(max(p[k] for p in pts) for k in range(3))
    return out


def from_studio_model(model):
    """Converts a legacy StudioModel into canonical meshes (rigid weights become one bone)."""
    meshes = []
    for mesh in model.meshes:
        cm = CanonicalMesh(mesh.material, body_part=getattr(mesh, "group", "") or "",
                           lod=getattr(model, "lod", 0))
        meta = {}
        if getattr(mesh, "mdl_ofs", None) is not None:
            meta["mdl_ofs"] = mesh.mdl_ofs
        if getattr(mesh, "key", None) is not None:
            meta["key"] = mesh.key
        if getattr(mesh, "is_arms", False):
            meta["is_arms"] = True
        cm.meta = meta
        pos_map = {}
        vertex_pos = []
        for v in mesh.verts:
            key = (round(float(v[5]), 3), round(float(v[6]), 3), round(float(v[7]), 3))
            pi = pos_map.get(key)
            if pi is None:
                pi = pos_map[key] = len(cm.positions)
                cm.positions.append((float(v[5]), float(v[6]), float(v[7])))
            vertex_pos.append(pi)
        bones = getattr(mesh, "bones", None) or []
        srcs = getattr(mesh, "src", None) or []
        for tri in mesh.tris:
            cids = []
            for vi in tri:
                v = mesh.verts[vi]
                bone = int(bones[vi]) if vi < len(bones) else 0
                src = int(srcs[vi]) if vi < len(srcs) else -1
                cids.append(len(cm.corners))
                cm.corners.append(Corner(
                    vertex_pos[vi],
                    (float(v[2]), float(v[3]), float(v[4])),
                    (float(v[0]), float(v[1])),
                    ((bone, 1.0),),
                    None,
                    src,
                ))
            cm.triangles.append(tuple(cids))
        try:
            cm.bone_groups = HalfEdgeTopology(cm).bone_groups()
        except (ValueError, IndexError):
            cm.bone_groups = ()
        meshes.append(cm)
    return meshes
