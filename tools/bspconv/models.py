"""Reader for Source studio models (.mdl + .vvd + .dx90.vtx) with prop physics info from .phy.

It extracts one static mesh per model (body part 0 / sub-model 0 / skin 0), picking the most
detailed LOD that fits a triangle budget, since the PSP can't afford full-detail props. The PSP-1000's
low-detail packs pass root_lod=2, like Source's r_rootlod (Model Detail: Low), to start from a coarser LOD.
"""

import struct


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
               strict=False):
    """Loads a studio model through the strict readers in bspconv.model.load."""
    from .model.load import load_model as _load
    return _load(fs, mdl_path, max_tris, skin=skin, decimate=decimate, bodygroups=bodygroups,
                 force_lod=force_lod, root_lod=root_lod, strict=strict)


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
    """Shrinks a model without a fitting embedded LOD by edge collapse. Vertex clustering tears
    detailed props and viewmodels apart at their UV seams, so all callers use the QEM path now."""
    _qem_decimate(m, target)


def _split_budget(counts, target, weights=None):
    """Splits a triangle budget across parts by importance (surface area x triangle count when
    weights are given), keeping up to four triangles for small parts within a limited floor pool.
    Tiny detailed pieces still survive, but many of them cannot take the budget from the main shape."""
    total = sum(counts)
    if total <= target or total <= 0:
        return list(counts)
    n = len(counts)
    budget = [0] * n
    active = [i for i, c in enumerate(counts) if c > 0]
    if not active:
        return budget
    w = [max(0.0, float(weights[i])) if (weights is not None and i < len(weights)) else float(counts[i])
         for i in range(n)]
    if sum(w[i] for i in active) <= 0:
        w = [float(c) for c in counts]
    if target < len(active):
        for i in sorted(active, key=lambda i: (w[i], counts[i]), reverse=True)[:max(0, target)]:
            budget[i] = 1
        return budget
    for i in active:
        budget[i] = 1
    extra = target - len(active)
    if extra <= 0:
        return budget
    # Keep up to four triangles on every part, but spend at most a fifth of the budget on those
    # floors; other small parts get one triangle each and the rest goes by importance.
    floor_pool = min(extra, max(0, target // 5))
    while floor_pool > 0:
        changed = False
        for i in sorted(active, key=lambda i: counts[i]):
            if floor_pool <= 0:
                break
            if budget[i] < min(counts[i], 4):
                budget[i] += 1
                floor_pool -= 1
                changed = True
        if not changed:
            break
    left = target - sum(budget)
    # Water-fill the rest by weight, never assigning a part more than its own triangle count.
    cand = [i for i in active if budget[i] < counts[i] and w[i] > 0]
    while left > 0 and cand:
        tw = sum(w[i] for i in cand)
        if tw <= 0:
            break
        shares = [left * w[i] / tw for i in cand]
        added = 0
        for k, i in enumerate(cand):
            room = counts[i] - budget[i]
            add = min(room, int(shares[k]))
            budget[i] += add
            left -= add
            added += add
        cand = [i for i in cand if budget[i] < counts[i] and w[i] > 0]
        if added == 0:
            if not cand or left <= 0:
                break
            # Everything left has a share below one triangle: give one to the biggest remainder.
            k = max(range(len(cand)), key=lambda j: shares[j] - int(shares[j])) if len(cand) == len(shares) else 0
            i = cand[k]
            budget[i] += 1
            left -= 1
            cand = [i for i in cand if budget[i] < counts[i] and w[i] > 0]
    return budget


def _qem_decimate(m, target, protected_groups=None):
    """Quadric edge collapse (Garland & Heckbert) across all of the model's meshes, for characters with no low
    LODs of their own (a 30,000-triangle Workshop player model down to the PSP's 900). Clustering tears such
    models apart at their UV seams; this keeps each part's shape. Vertices are welded by position inside each
    mesh; each triangle corner keeps its own UV, normal and bone, so only positions move (onto the edge's
    other end). Open edges and UV/normal seams are held by extra planes, mesh borders and rigid bone seams
    never collapse, every disconnected part and rigid bone island keeps its own triangle share, and a
    collapse that would turn a triangle over is refused."""
    import heapq

    import numpy as np

    pos_of = {}
    P = []
    node_mesh = []
    corner_pos = []  # per mesh: its vertices' welded position ids
    for mi, mesh in enumerate(m.meshes):
        ids = []
        for v in mesh.verts:
            key = (mi, round(v[5], 3), round(v[6], 3), round(v[7], 3))
            i = pos_of.get(key)
            if i is None:
                i = pos_of[key] = len(P)
                P.append(v[5:8])
                node_mesh.append(mi)
            ids.append(i)
        corner_pos.append(ids)
    P = np.array(P, float)
    tris = []  # [pa, pb, pc, mesh, (va, vb, vc)]
    tri_area = []
    tri_bones = []
    for mi, mesh in enumerate(m.meshes):
        ids = corner_pos[mi]
        for t in mesh.tris:
            p = [ids[t[0]], ids[t[1]], ids[t[2]]]
            if len(set(p)) == 3:
                tris.append([p[0], p[1], p[2], mi, t])
                tri_bones.append({mesh.bones[v] if v < len(mesh.bones) else 0 for v in t})
                pa, pb, pc = P[p[0]], P[p[1]], P[p[2]]
                tri_area.append(0.5 * float(np.linalg.norm(np.cross(pb - pa, pc - pa))))
    if len(tris) <= target:
        return
    n = len(P)
    Q = np.zeros((n, 4, 4))
    vt = [set() for _ in range(n)]
    edge_info = {}  # (a, b) -> [(triangle, corner attr at a, corner attr at b)]

    def corner_attr(mesh, vi):
        v = mesh.verts[vi]
        bone = mesh.bones[vi] if vi < len(mesh.bones) else 0
        return (v[0], v[1], v[2], v[3], v[4], bone)

    def same_corner(x, y):
        return (abs(x[0] - y[0]) < 1e-4 and abs(x[1] - y[1]) < 1e-4
                and x[2] * y[2] + x[3] * y[3] + x[4] * y[4] > 0.999 and x[5] == y[5])

    for ti, (a, b, c, mi, t) in enumerate(tris):
        mesh = m.meshes[mi]
        attrs = [corner_attr(mesh, t[k]) for k in range(3)]
        nrm = np.cross(P[b] - P[a], P[c] - P[a])
        area = np.linalg.norm(nrm)
        if area > 1e-12:
            pl = np.append(nrm / area, -np.dot(nrm / area, P[a]))
            Q[a] += np.outer(pl, pl) * area
            Q[b] += np.outer(pl, pl) * area
            Q[c] += np.outer(pl, pl) * area
        for x in (a, b, c):
            vt[x].add(ti)
        p = (a, b, c)
        for k in range(3):
            ea, eb = p[k], p[(k + 1) % 3]
            if ea < eb:
                key, aa, ab = (ea, eb), attrs[k], attrs[(k + 1) % 3]
            else:
                key, aa, ab = (eb, ea), attrs[(k + 1) % 3], attrs[k]
            edge_info.setdefault(key, []).append((ti, aa, ab))
    # Open edges and UV/normal/bone seams: hold them with a plane through the edge, upright to its
    # triangle, weighted heavily. This keeps texture seams, hard edges and skinning boundaries intact
    # while the rest of the mesh decimates. Edges on a rigid bone seam are locked outright so animated
    # view-model parts stay attached to their own bones. Each lock is kept at both endpoints and moves
    # with the surviving endpoint when a vertex collapses along an ordinary edge.
    locked = [set() for _ in range(n)]
    for (a, b), recs in edge_info.items():
        ts = list(dict.fromkeys(r[0] for r in recs))
        ref_a, ref_b = recs[0][1], recs[0][2]
        bone_seam = (any(ra[5] != rb[5] for _ti, ra, rb in recs)
                     or any(ra[5] != ref_a[5] or rb[5] != ref_b[5] for _ti, ra, rb in recs[1:]))
        if bone_seam:
            locked[a].add(b)
            locked[b].add(a)
        seam = len(ts) == 1 or bone_seam
        if not seam:
            seam = any(not same_corner(ref_a, ra) or not same_corner(ref_b, rb) for _ti, ra, rb in recs[1:])
        if seam:
            t = tris[ts[0]]
            tn = np.cross(P[t[1]] - P[t[0]], P[t[2]] - P[t[0]])
            d = P[b] - P[a]
            side = np.cross(d, tn)
            ln = np.linalg.norm(side)
            if ln > 1e-12:
                side /= ln
                pl = np.append(side, -np.dot(side, P[a]))
                w = np.outer(pl, pl) * float(np.dot(d, d)) * 20.0
                Q[a] += w
                Q[b] += w

    # Every disconnected part and every rigid bone island keeps its own share of the budget, so a
    # wheel, hand, finger or small moving weapon part is not collapsed away while a larger mesh uses
    # up all the triangles. Locked bone seams count as cuts, so each rigid bone part gets a floor.
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for a, b, c, _mi, _t in tris:
        for x, y in ((a, b), (b, c), (c, a)):
            if y not in locked[x]:
                union(x, y)
    comp_of_root = {}
    comp_of_node = [0] * n
    for i in range(n):
        root = find(i)
        comp = comp_of_root.get(root)
        if comp is None:
            comp = comp_of_root[root] = len(comp_of_root)
        comp_of_node[i] = comp
    tri_comp = [comp_of_node[t[0]] for t in tris]
    comp_count = [0] * len(comp_of_root)
    comp_area = [0.0] * len(comp_of_root)
    comp_bones = [set() for _ in range(len(comp_count))]
    for ti, comp in enumerate(tri_comp):
        comp_count[comp] += 1
        comp_area[comp] += tri_area[ti]
        comp_bones[comp].update(tri_bones[ti])
    # Weight parts by surface area and triangle count together: a small, dense part (the toolgun's
    # spool, screen and wiring) must not take as many triangles as the large body around it.
    comp_weight = [(comp_area[i] * comp_count[i]) ** 0.5 if comp_count[i] > 0 else 0.0
                   for i in range(len(comp_count))]
    # Reserve most of each part's fair share as a floor. A part whose edges cannot collapse further
    # leaves the rest of the budget to the other parts instead of blocking the total budget.
    if protected_groups:
        # Protected rigid groups (the hands) keep a hard minimum triangle floor before any
        # budget goes to the rest of the mesh.
        comp_budget = [0] * len(comp_count)
        protected = set()
        protected_left = target
        for bone_set, floor in protected_groups:
            allowed = set(bone_set)
            group = [c for c in range(len(comp_count))
                     if comp_count[c] > 0 and c not in protected and comp_bones[c]
                     and comp_bones[c] <= allowed]
            if not group or protected_left <= 0:
                continue
            want = min(sum(comp_count[c] for c in group), max(0, int(floor)), protected_left)
            shares = _split_budget([comp_count[c] for c in group], want)
            for c, s in zip(group, shares):
                comp_budget[c] = s
                protected.add(c)
                protected_left -= s
        rest = [c for c in range(len(comp_count)) if comp_count[c] > 0 and c not in protected]
        if rest and protected_left > 0:
            shares = _split_budget([comp_count[c] for c in rest], protected_left,
                                   [comp_weight[c] for c in rest])
            for c, s in zip(rest, shares):
                comp_budget[c] = min(comp_count[c], max(1, s * 3 // 4)) if s > 0 else 0
    else:
        comp_shares = _split_budget(comp_count, target, comp_weight)
        comp_budget = [min(c, max(1, s * 3 // 4)) if c > 0 else 0 for c, s in zip(comp_count, comp_shares)]
    live_comp = list(comp_count)

    def edge_plan(a, b):
        """(error, best position) for collapsing edge (a, b): an endpoint or the optimal point on it."""
        q = Q[a] + Q[b]
        pa, pb = P[a], P[b]
        ha, hb = np.append(pa, 1.0), np.append(pb, 1.0)
        best_pos = pa
        best_cost = float(ha @ q @ ha)
        cb = float(hb @ q @ hb)
        if cb < best_cost:
            best_pos, best_cost = pb, cb
        A = q[:3, :3]
        if abs(float(np.linalg.det(A))) > 1e-9:
            try:
                x = np.linalg.solve(A, -q[:3, 3])
            except np.linalg.LinAlgError:
                x = None
            if x is not None and np.all(np.isfinite(x)):
                d = pb - pa
                dd = float(np.dot(d, d))
                t = float(np.dot(x - pa, d)) / dd if dd > 1e-16 else 0.0
                x = pa + d * min(1.0, max(0.0, t))  # keep it on the edge
                hx = np.append(x, 1.0)
                cx = float(hx @ q @ hx)
                if cx < best_cost:
                    best_pos, best_cost = x, cx
        return max(0.0, best_cost), best_pos

    heap = []
    for a, b in edge_info:
        c, _x = edge_plan(a, b)
        heapq.heappush(heap, (c, a, b))
    alive_v = [True] * n
    alive_t = [True] * len(tris)
    live = len(tris)

    def flips(u, v, pos):
        for ti in set(vt[u]) | set(vt[v]):
            if not alive_t[ti]:
                continue
            t = tris[ti]
            if u in t[:3] and v in t[:3]:
                continue  # this triangle collapses away
            p = [P[x] for x in t[:3]]
            before = np.cross(p[1] - p[0], p[2] - p[0])
            lb = float(np.linalg.norm(before))
            if lb <= 1e-12:
                continue
            q = [pos if x == u or x == v else P[x] for x in t[:3]]
            after = np.cross(q[1] - q[0], q[2] - q[0])
            la = float(np.linalg.norm(after))
            if la < 1e-9 or float(np.dot(before, after)) < 0.2 * lb * la:
                return True
        return False

    while live > target and heap:
        c, u, v = heapq.heappop(heap)
        if not (alive_v[u] and alive_v[v]) or node_mesh[u] != node_mesh[v] or v in locked[u]:
            continue
        killed = [ti for ti in vt[u] if alive_t[ti] and v in tris[ti][:3]]
        if not killed:
            continue
        comp = comp_of_node[u]
        if live_comp[comp] - len(killed) < comp_budget[comp]:
            continue
        c_now, pos = edge_plan(u, v)
        if abs(c - c_now) > 1e-6 * max(1.0, abs(c)):
            continue  # stale: the quadrics changed since this was queued
        if flips(u, v, pos):
            continue
        for ti in killed:
            alive_t[ti] = False
            live -= 1
            live_comp[comp] -= 1
            for x in tris[ti][:3]:
                vt[x].discard(ti)
        for ti in list(vt[u]):
            if not alive_t[ti]:
                continue
            t = tris[ti]
            for k in range(3):
                if t[k] == u:
                    t[k] = v
            vt[v].add(ti)
        vt[u].clear()
        # Seam locks follow the surviving endpoint, so a later collapse cannot cross a bone seam that
        # moved when its vertex collapsed along an ordinary edge.
        for x in list(locked[u]):
            locked[x].discard(u)
            if x != v:
                locked[x].add(v)
                locked[v].add(x)
        locked[u].clear()
        alive_v[u] = False
        P[v] = pos
        Q[v] += Q[u]
        nbrs = {x for ti in vt[v] if alive_t[ti] for x in tris[ti][:3]} - {v}
        for x in nbrs:
            if alive_v[x]:
                c1, _x1 = edge_plan(x, v)
                heapq.heappush(heap, (c1, x, v))

    # Back into meshes: a vertex per (corner's own vertex, where it now is)
    for mi, mesh in enumerate(m.meshes):
        out_of = {}
        verts, bones, src, out = [], [], [], []
        for ti, t in enumerate(tris):
            if not alive_t[ti] or t[3] != mi:
                continue
            tri = []
            for k in range(3):
                key = (t[4][k], t[k])
                idx = out_of.get(key)
                if idx is None:
                    idx = out_of[key] = len(verts)
                    ov = mesh.verts[t[4][k]]
                    verts.append(tuple(ov[:5]) + tuple(float(x) for x in P[t[k]]))
                    bones.append(mesh.bones[t[4][k]] if t[4][k] < len(mesh.bones) else 0)
                    src.append(mesh.src[t[4][k]] if t[4][k] < len(mesh.src) else -1)
                tri.append(idx)
            out.append(tuple(tri))
        # Drop triangles that became degenerate or duplicate, then remove unused vertices.
        clean = []
        seen = set()
        for a, b, c in out:
            if a == b or b == c or a == c:
                continue
            key = tuple(sorted((a, b, c)))
            if key in seen:
                continue
            pa, pb, pc = verts[a][5:], verts[b][5:], verts[c][5:]
            e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
            e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
            cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
            if cr[0] * cr[0] + cr[1] * cr[1] + cr[2] * cr[2] <= 1e-12:
                continue
            seen.add(key)
            clean.append((a, b, c))
        used = sorted({i for tri in clean for i in tri})
        if len(used) != len(verts) or used != list(range(len(verts))):
            remap = {old: new for new, old in enumerate(used)}
            verts = [verts[i] for i in used]
            bones = [bones[i] for i in used]
            src = [src[i] for i in used]
            clean = [(remap[a], remap[b], remap[c]) for a, b, c in clean]
        mesh.verts, mesh.bones, mesh.tris, mesh.src = verts, bones, clean, src
    m.meshes = [mesh for mesh in m.meshes if mesh.tris]
    m.tris = sum(len(mesh.tris) for mesh in m.meshes)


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
