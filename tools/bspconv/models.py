"""Reader for Source studio models (.mdl + .vvd + .dx90.vtx) with prop physics info from .phy.

It extracts one static mesh per model (body part 0 / sub-model 0 / skin 0), picking the most
detailed LOD that fits a triangle budget, since the PSP can't afford full-detail props. The PSP-1000's
low-detail packs pass root_lod=2, like Source's r_rootlod (Model Detail: Low), to start from a coarser LOD.

The model reader uses the strict readers in bspconv.source and the canonical mesh in bspconv.model.
This module keeps the legacy rigid ModelMesh/StudioModel contract used by the packers.
"""

import struct

from .model.budget import split_budget as _split_budget


class ModelMesh:
    def __init__(self, material):
        self.material = material  # materials/ path without extension
        self.group = ""           # the bodypart it came from
        self.verts = []           # (u, v, nx, ny, nz, x, y, z)
        self.bones = []           # per vertex: the bone it follows (rigid skinning)
        self.tris = []
        self.src = []             # per vertex: its index in the MDL mesh (what face flexes refer to)
        self.mdl_ofs = None       # the mstudiomesh_t in the .mdl, for its flexes (faces.py)
        self.key = None           # (bodypart, mesh): the same mesh in another LOD has the same key


class StudioModel:
    def __init__(self, name):
        self.name = name
        self.meshes = []
        self.mins = None
        self.maxs = None
        self.mass = None
        self.surfaceprop = None
        self.lod = 0
        self.num_lods = 1
        self.tris = 0


def load_model(fs, mdl_path, max_tris, skin=0, decimate=True, bodygroups=None, force_lod=None, root_lod=0,
               strict=False, prefer_detail=False):
    """Loads a studio model through the strict readers and canonical mesh in bspconv.model."""
    from .model.load import load_model as _load
    return _load(fs, mdl_path, max_tris, skin=skin, decimate=decimate, bodygroups=bodygroups,
                 force_lod=force_lod, root_lod=root_lod, strict=strict, prefer_detail=prefer_detail)


def load_model_lods(fs, mdl_path, skin=0, bodygroups=None):
    """Returns every valid authored LOD without simplification (used by the hand path)."""
    from .model.load import load_model_lods as _load_lods
    return _load_lods(fs, mdl_path, skin=skin, bodygroups=bodygroups)


def _open_vtx(data, version):
    """Compatibility wrapper for tests: strict VTX parse for a given MDL version."""
    from .source.studio import read_vtx
    return read_vtx(data, "<vtx>", mdl_version=version)


def pose_in_sequence(fs, mdl_path, m, label=""):
    """Moves an animated model's vertices to the first frame of a sequence (label, or its first one).

    Source draws a prop_dynamic in its default animation, not in the reference pose its vertices are
    stored in, and some models' reference pose is turned or opened (TF2's resupply locker faced the wall).
    Returns True if anything moved."""
    from .animation import AnimDesc, Skeleton

    try:
        sk = Skeleton(fs, mdl_path)
        seqs = sk.base.sequences()
    except (ValueError, struct.error, IndexError):
        return False
    if len(sk.bones) < 2 or not seqs:
        return False
    pick = next((s for s in seqs if label and s[0].lower() == label.lower()), seqs[0])
    if not 0 <= pick[2] < sk.base.num_anims:
        return False
    try:
        skin = sk.skin_matrices(sk.local_pose(0, AnimDesc(sk.base, pick[2]), 0.0))
    except (struct.error, IndexError, KeyError):
        return False
    ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    if all(abs(s[r][c] - ident[r][c]) < 1e-3 for s in skin for r in range(3) for c in range(4)):
        return False
    for mesh in m.meshes:
        out = []
        for v, b in zip(mesh.verts, mesh.bones):
            s = skin[b] if 0 <= b < len(skin) else ident
            n = [s[r][0] * v[2] + s[r][1] * v[3] + s[r][2] * v[4] for r in range(3)]
            p = [s[r][0] * v[5] + s[r][1] * v[6] + s[r][2] * v[7] + s[r][3] for r in range(3)]
            out.append((v[0], v[1], *n, *p))
        mesh.verts = out
    pts = [v[5:8] for mesh in m.meshes for v in mesh.verts]
    m.mins = tuple(min(p[k] for p in pts) for k in range(3))
    m.maxs = tuple(max(p[k] for p in pts) for k in range(3))
    return True


def _decimate(m, target):
    """Shrinks a model without a fitting embedded LOD by canonical half-edge simplification."""
    return _qem_decimate(m, target)


def _qem_decimate(m, target, protected_groups=None):
    """Legacy adapter: converts a StudioModel to canonical meshes, simplifies and converts back."""
    from .model.adapt import from_studio_model, to_studio_model
    from .model.simplify import simplify_model

    # Give protected hand groups a margin from the spare budget so rebuild cleanup can
    # drop a few degenerate or duplicate triangles without losing the real floor.
    floor_groups = protected_groups
    if protected_groups:
        floors = [max(0, int(floor)) for _bones, floor in protected_groups]
        sets = [set(bones) for bones, _floor in protected_groups]
        # Bone sets that share a bone are one family. A nested floor (fingers inside the
        # hand floor) does not add to the reserve; the family keeps its largest floor.
        parent = list(range(len(sets)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(len(sets)):
            for j in range(i + 1, len(sets)):
                if sets[i] & sets[j]:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri
        family_floor = {}
        for i, floor in enumerate(floors):
            r = find(i)
            family_floor[r] = max(family_floor.get(r, 0), floor)
        spare = target - sum(family_floor.values())
        boost = spare // (2 * len(family_floor)) if spare > 0 and family_floor else 0
        if boost > 0:
            floor_groups = [(bones, floor + boost) for (bones, floor) in protected_groups]
    meshes = from_studio_model(m)
    report = simplify_model(meshes, target, protected_groups=floor_groups)
    if report.final_tris > target:
        # Real first-person rigs can have open shells, smooth skin across many bones, or
        # many small sealed parts that the topology-locked pass cannot shrink to the
        # budget. Retry from the clean source with the relaxed pass. It keeps the
        # protected hand and finger floors and triangle orientation. Seams inside one
        # hand or between unprotected bones may collapse; seam edges may move to the
        # other bone. Rigid weights follow the surviving vertex's bone.
        meshes = from_studio_model(m)
        report = simplify_model(meshes, target, protected_groups=floor_groups, relaxed=True)
    out = to_studio_model(meshes, m.name)
    m.meshes = out.meshes
    m.tris = out.tris
    if out.mins is not None:
        m.mins, m.maxs = out.mins, out.maxs
    return report


def _fix_winding(m):
    """Makes triangles counter-clockwise seen from outside, to match the world's culling convention.

    Source models wind clockwise. The vertex normals decide, rather than assuming.
    """
    score = 0.0
    for mesh in m.meshes:
        for a, b, c in mesh.tris:
            pa, pb, pc = mesh.verts[a][5:], mesh.verts[b][5:], mesh.verts[c][5:]
            e1 = [pb[k] - pa[k] for k in range(3)]
            e2 = [pc[k] - pa[k] for k in range(3)]
            cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
            n = [mesh.verts[a][2 + k] + mesh.verts[b][2 + k] + mesh.verts[c][2 + k] for k in range(3)]
            score += cr[0] * n[0] + cr[1] * n[1] + cr[2] * n[2]
    if score < 0:
        for mesh in m.meshes:
            mesh.tris = [(a, c, b) for a, b, c in mesh.tris]
