"""Topology-safe half-edge simplification for canonical meshes (rewrite phase 3).

Rules:
- Collapse only manifold edges whose link condition holds.
- Lock open border edges and every edge that touches an open border vertex.
- Lock rigid bone borders and non-manifold edges.
- Reject any collapse that flips a triangle, creates a degenerate triangle or changes
  a triangle's orientation.
- Interpolate UVs, normals, colours and all bone weights at the new point, per triangle
  side, so UV seams and hard-normal seams keep both sides. The new attribute value is
  evaluated from the triangle's own affine chart at the collapsed point, not copied
  from the old corner.
- Budget by connected part (cut at rigid bone seams) and protected role groups.
- Validate the result and return a per-part report.
"""

import heapq
import math
from dataclasses import dataclass, field

import numpy as np

from .budget import split_budget
from .mesh import (MAX_WEIGHTS, Corner, MeshValidationError, dominant_bone, validate_model_meshes)
from .topology import HalfEdgeTopology

BARYCENTRIC_LIMIT = 4.0
MIN_NORMAL_DOT = 0.2


@dataclass
class PartReport:
    mesh_index: int  # index in the resulting meshes list; -1 when the mesh lost all triangles
    material: str
    start_tris: int
    final_tris: int
    share: int
    budget: int
    protected: bool = False
    lost_over_share: bool = False


@dataclass
class SimplifyReport:
    start_tris: int
    final_tris: int
    target: int
    parts: list = field(default_factory=list)

    @property
    def over_share(self):
        return [part for part in self.parts if part.lost_over_share]


def _ek(a, b):
    return (a, b) if a < b else (b, a)


def simplify_model(meshes, target, protected_groups=None, relaxed=False):
    """Simplifies a list of CanonicalMesh objects in place to at most target triangles.

    protected_groups: [(set of bone indices, floor triangles), ...]. Components whose
    bones all belong to the set keep at least the floor before other parts get budget.
    relaxed: fallback mode for real meshes with open borders or many small closed parts.
    It drops the border, non-manifold and link-condition locks, keeps the floors of the
    protected bone groups and the orientation of every triangle, and can move a rigid
    bone seam inside one group (or between unprotected bones). Seams between a protected
    group and other bones stay fixed. Protected floors are counted for the whole group,
    not per connected part, so a mesh cut into many small bone parts can still reach the
    target. Rigid single-bone skin weights follow the surviving vertex's bone. If locked
    edges still leave the mesh above the target, the smallest leftover triangles that no
    protected floor needs are dropped.
    Returns a SimplifyReport with one entry per connected part.
    """
    if not isinstance(meshes, list):
        meshes = list(meshes)
    meshes_in = meshes
    target = int(target)
    if target < 0:
        raise ValueError("simplification target cannot be negative")
    if not meshes_in:
        return SimplifyReport(0, 0, target, [])
    if target <= 0:
        raise ValueError("simplification target must be at least 1")

    nodes_pos = []
    corners = []
    tri_corners = []
    tri_mesh = []
    alive_tri = []
    node_tris = []
    edge_tris = {}

    for mi, mesh in enumerate(meshes_in):
        local_to_node = []
        for pos in mesh.positions:
            node = len(nodes_pos)
            nodes_pos.append(np.array(pos, dtype=float))
            node_tris.append(set())
            local_to_node.append(node)
        for tri in mesh.triangles:
            cids = []
            for ci in tri:
                c = mesh.corners[ci]
                cid = len(corners)
                corners.append((
                    local_to_node[c.position],
                    tuple(float(x) for x in c.normal),
                    tuple(float(x) for x in c.uv),
                    None if c.color is None else tuple(float(x) for x in c.color),
                    tuple((int(b), float(w)) for b, w in c.weights),
                    int(c.src),
                ))
                cids.append(cid)
            tid = len(tri_corners)
            tri_corners.append(tuple(cids))
            tri_mesh.append(mi)
            alive_tri.append(True)
            ps = [corners[c][0] for c in cids]
            for cid in cids:
                node_tris[corners[cid][0]].add(tid)
            for u, v in ((ps[0], ps[1]), (ps[1], ps[2]), (ps[2], ps[0])):
                edge_tris.setdefault(_ek(u, v), set()).add(tid)

    if not tri_corners:
        return SimplifyReport(0, 0, target, [])

    per_node_bones = [set() for _ in nodes_pos]
    for c in corners:
        per_node_bones[c[0]].add(dominant_bone(c[4]))
    node_bone = [next(iter(bones)) if len(bones) == 1 else None for bones in per_node_bones]

    tri_ps = [tuple(corners[c][0] for c in tc) for tc in tri_corners]

    # Quadrics from the initial triangle planes.
    Q = np.zeros((len(nodes_pos), 4, 4))
    for tid in range(len(tri_corners)):
        a, b, c = (nodes_pos[n] for n in tri_ps[tid])
        nrm = np.cross(b - a, c - a)
        area = float(np.linalg.norm(nrm))
        if area > 1e-12:
            unit = nrm / area
            pl = np.append(unit, -float(np.dot(unit, a)))
            w = np.outer(pl, pl) * area
            for n in tri_ps[tid]:
                Q[n] += w

    # Constraint planes keep open borders, partial seams and rigid bone seams in shape.
    def corner_at(tid, node):
        for cid in tri_corners[tid]:
            if corners[cid][0] == node:
                return corners[cid]
        return None

    def seam_edge(tids):
        if len(tids) != 2:
            return False
        t0, t1 = tids
        shared = set(tri_ps[t0]) & set(tri_ps[t1])
        if len(shared) != 2:
            return False
        for node in shared:
            c0, c1 = corner_at(t0, node), corner_at(t1, node)
            if c0 is None or c1 is None:
                return False
            if abs(c0[2][0] - c1[2][0]) > 1e-4 or abs(c0[2][1] - c1[2][1]) > 1e-4:
                return True
            n0, n1 = np.asarray(c0[1], float), np.asarray(c1[1], float)
            if float(np.dot(n0, n1)) < 0.999:
                return True
        return False

    border_nodes = set()
    for key, tids in edge_tris.items():
        u, v = key
        if len(tids) == 1:
            border_nodes.add(u)
            border_nodes.add(v)
        bone_locked = node_bone[u] is None or node_bone[v] is None or node_bone[u] != node_bone[v]
        border = len(tids) == 1
        seam = (not border) and (len(tids) == 2) and seam_edge(list(tids))
        if border or seam or bone_locked:
            t = next(iter(tids))
            p0, p1, p2 = (nodes_pos[n] for n in tri_ps[t])
            tn = np.cross(p1 - p0, p2 - p0)
            d = nodes_pos[v] - nodes_pos[u]
            side = np.cross(d, tn)
            ln = float(np.linalg.norm(side))
            if ln > 1e-12:
                side = side / ln
                pl = np.append(side, -float(np.dot(side, nodes_pos[u])))
                w = np.outer(pl, pl) * float(np.dot(d, d)) * 20.0
                Q[u] += w
                Q[v] += w

    # Connected parts, cut at rigid bone borders so small moving parts keep their own budget.
    parent = list(range(len(tri_corners)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for (u, v), tids in edge_tris.items():
        if node_bone[u] is None or node_bone[v] is None or node_bone[u] != node_bone[v]:
            continue
        tids = list(tids)
        for tid in tids[1:]:
            union(tids[0], tid)
    comp_index = {}
    comp_of_tri = []
    for tid in range(len(tri_corners)):
        root = find(tid)
        c = comp_index.get(root)
        if c is None:
            c = comp_index[root] = len(comp_index)
        comp_of_tri.append(c)
    ncomp = len(comp_index)
    comp_count = [0] * ncomp
    comp_area = [0.0] * ncomp
    comp_bones = [set() for _ in range(ncomp)]
    comp_mesh = [-1] * ncomp
    comp_material = [""] * ncomp
    for tid in range(len(tri_corners)):
        c = comp_of_tri[tid]
        comp_count[c] += 1
        a, b, d = (nodes_pos[n] for n in tri_ps[tid])
        comp_area[c] += 0.5 * float(np.linalg.norm(np.cross(b - a, d - a)))
        if comp_mesh[c] < 0:
            comp_mesh[c] = tri_mesh[tid]
            comp_material[c] = meshes_in[tri_mesh[tid]].material
        for n in tri_ps[tid]:
            if node_bone[n] is not None:
                comp_bones[c].add(node_bone[n])

    comp_weight = [(comp_area[c] * comp_count[c]) ** 0.5 if comp_count[c] > 0 else 0.0
                   for c in range(ncomp)]
    comp_share = [0] * ncomp
    comp_budget = [0] * ncomp
    protected_set = set()
    if protected_groups:
        protected_left = target
        for bone_set, floor in protected_groups:
            allowed = set(bone_set)
            group = [c for c in range(ncomp)
                     if comp_count[c] > 0 and c not in protected_set
                     and comp_bones[c] and comp_bones[c] <= allowed]
            if not group or protected_left <= 0:
                continue
            want = min(sum(comp_count[c] for c in group), max(0, int(floor)), protected_left)
            shares = split_budget([comp_count[c] for c in group], want)
            for c, s in zip(group, shares):
                comp_share[c] = s
                comp_budget[c] = s
                protected_set.add(c)
                protected_left -= s
        rest = [c for c in range(ncomp) if comp_count[c] > 0 and c not in protected_set]
        if rest and protected_left > 0:
            shares = split_budget([comp_count[c] for c in rest], protected_left,
                                  [comp_weight[c] for c in rest])
            for c, s in zip(rest, shares):
                comp_share[c] = s
                comp_budget[c] = min(comp_count[c], max(1, s * 3 // 4)) if s > 0 else 0
    else:
        shares = split_budget(comp_count, target, comp_weight)
        for c, s in enumerate(shares):
            comp_share[c] = s
            comp_budget[c] = min(comp_count[c], max(1, s * 3 // 4)) if s > 0 else 0
    live_comp = list(comp_count)

    # Relaxed mode budgets by protection family instead of by connected part. Real first-person
    # meshes are cut at every rigid bone border into many tiny parts; giving each tiny part
    # its own floor keeps the model above the target. Protected bone sets that share a bone
    # are one family, so seams inside a hand (hand to fingers) may still collapse. Every
    # protected entry keeps its own floor, counted over all triangles whose bones are inside
    # its bone set (a finger floor is a subset of the hand floor).
    family_of_bone = {}
    group_sets = []
    group_floors = {}
    if relaxed and protected_groups:
        for gi, (bones, floor) in enumerate(protected_groups):
            group_sets.append({int(b) for b in bones})
            group_floors[gi] = max(0, int(floor))
        fam = list(range(len(group_sets)))

        def ffind(x):
            while fam[x] != x:
                fam[x] = fam[fam[x]]
                x = fam[x]
            return x

        for i in range(len(group_sets)):
            for j in range(i + 1, len(group_sets)):
                if group_sets[i] & group_sets[j]:
                    ra, rb = ffind(i), ffind(j)
                    if ra != rb:
                        fam[rb] = ra
        for gi, bones in enumerate(group_sets):
            for b in bones:
                family_of_bone.setdefault(b, ffind(gi))
    node_family = [family_of_bone.get(b, -1) if b is not None else -2 for b in node_bone]

    def tri_keeps(tid, override=None):
        """Indices of protected entries whose bone set holds all three corner bones."""
        if not group_sets:
            return ()
        bones_now = []
        for cid in tri_corners[tid]:
            node = corners[cid][0]
            bones_now.append(override.get(node, node_bone[node]) if override else node_bone[node])
        return [gi for gi, allowed in enumerate(group_sets)
                if all(b is not None and b in allowed for b in bones_now)]

    group_live = [0] * len(group_sets)
    if relaxed:
        for tid in range(len(tri_corners)):
            for gi in tri_keeps(tid):
                group_live[gi] += 1

    alive_node = [True] * len(nodes_pos)
    live = len(tri_corners)

    def tri_ps_now(tid):
        c0, c1, c2 = tri_corners[tid]
        return (corners[c0][0], corners[c1][0], corners[c2][0])

    def edge_orient(tid, u, v):
        a, b, c = tri_ps_now(tid)
        for x, y in ((a, b), (b, c), (c, a)):
            if x == u and y == v:
                return 1
            if x == v and y == u:
                return -1
        return 0

    def edge_alive_tids(u, v):
        return [tid for tid in edge_tris.get(_ek(u, v), ()) if alive_tri[tid]]

    def edge_plan(a, b):
        q = Q[a] + Q[b]
        pa, pb = nodes_pos[a], nodes_pos[b]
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
                t = min(1.0, max(0.0, t))
                x = pa + d * t
                hx = np.append(x, 1.0)
                cx = float(hx @ q @ hx)
                if cx < best_cost:
                    best_pos, best_cost = x, cx
        return max(0.0, best_cost), best_pos

    def is_manifold_edge_now(u, v):
        recs = edge_alive_tids(u, v)
        if len(recs) == 1:
            return True
        if len(recs) == 2:
            return edge_orient(recs[0], u, v) != edge_orient(recs[1], u, v)
        return False

    def node_manifold(node):
        tids = [tid for tid in node_tris[node] if alive_tri[tid]]
        if not tids:
            return True
        for tid in tids:
            a, b, c = tri_ps_now(tid)
            for x, y in ((a, b), (b, c), (c, a)):
                if node in (x, y) and not is_manifold_edge_now(x, y):
                    return False
        incident = {}
        for tid in tids:
            a, b, c = tri_ps_now(tid)
            for x, y in ((a, b), (b, c), (c, a)):
                if node in (x, y):
                    incident.setdefault(_ek(x, y), []).append(tid)
        adj = {tid: [] for tid in tids}
        for recs in incident.values():
            if len(recs) == 2:
                adj[recs[0]].append(recs[1])
                adj[recs[1]].append(recs[0])
        seen = {tids[0]}
        stack = [tids[0]]
        while stack:
            t = stack.pop()
            for other in adj[t]:
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        return len(seen) == len(tids)

    def link_condition_ok(u, v):
        recs = edge_alive_tids(u, v)
        if len(recs) not in (1, 2):
            return False
        if len(recs) == 2 and edge_orient(recs[0], u, v) == edge_orient(recs[1], u, v):
            return False
        expected = set()
        for tid in recs:
            a, b, c = tri_ps_now(tid)
            opp = next((n for n in (a, b, c) if n != u and n != v), None)
            if opp is None:
                return False
            expected.add(opp)
        if len(expected) != len(recs):
            return False
        common = (neighbors_now(u) & neighbors_now(v)) - {u, v}
        return common == expected

    def neighbors_now(node):
        out = set()
        for tid in node_tris[node]:
            if alive_tri[tid]:
                a, b, c = tri_ps_now(tid)
                if a != node:
                    out.add(a)
                if b != node:
                    out.add(b)
                if c != node:
                    out.add(c)
        return out

    def edge_locked(u, v):
        recs = edge_alive_tids(u, v)
        if not recs:
            return True
        if not relaxed:
            if len(recs) != 2:
                return True  # border or non-manifold edge
            if edge_orient(recs[0], u, v) == edge_orient(recs[1], u, v):
                return True  # two triangles on the same side of the edge
            if u in border_nodes or v in border_nodes:
                return True  # keep open borders fixed
        bu, bv = node_bone[u], node_bone[v]
        if bu is None or bv is None:
            return True  # unknown bone at a shared position
        if bu == bv:
            return False
        if not relaxed:
            return True  # rigid bone border
        # Relaxed: a seam may collapse inside one protection family or between unprotected
        # bones, but never across the border of a protected hand family.
        return node_family[u] != node_family[v]

    def plan_collapse(u, v, pos, killed):
        """Checks a collapse and returns the corner updates, or None if it is unsafe."""
        w = np.asarray(pos, dtype=float)
        killed_set = set(killed)
        affected = [tid for tid in (node_tris[u] | node_tris[v])
                    if alive_tri[tid] and tid not in killed_set]
        updates = []
        target_bone = node_bone[v]
        if target_bone is None:
            return None
        for tid in affected:
            cids = tri_corners[tid]
            ps_old = [nodes_pos[corners[c][0]] for c in cids]
            old_n = np.cross(ps_old[1] - ps_old[0], ps_old[2] - ps_old[0])
            ln = float(np.linalg.norm(old_n))
            if ln <= 1e-12:
                return None
            ps_new = [w if corners[c][0] in (u, v) else p for c, p in zip(cids, ps_old)]
            new_n = np.cross(ps_new[1] - ps_new[0], ps_new[2] - ps_new[0])
            ln2 = float(np.linalg.norm(new_n))
            if ln2 <= 1e-6:
                return None
            if float(np.dot(old_n, new_n)) < MIN_NORMAL_DOT * ln * ln2:
                return None
            n2 = ln * ln
            b0 = float(np.dot(np.cross(ps_old[1] - w, ps_old[2] - w), old_n)) / n2
            b1 = float(np.dot(np.cross(ps_old[2] - w, ps_old[0] - w), old_n)) / n2
            b2 = 1.0 - b0 - b1
            if max(abs(b0), abs(b1), abs(b2)) > BARYCENTRIC_LIMIT:
                return None
            bs = (b0, b1, b2)
            has_color = any(corners[c][3] is not None for c in cids)
            # The legacy rigid pipeline stores one bone per corner. Moving a seam onto the
            # surviving vertex then simply rebinds the corner to that vertex's bone; there
            # are no blended weights to interpolate. Multi-bone corners keep the old rule.
            rigid = relaxed and all(
                len(corners[c][4]) == 1 and abs(corners[c][4][0][1] - 1.0) <= 1e-6 for c in cids)
            for slot, cid in enumerate(cids):
                node = corners[cid][0]
                if node not in (u, v):
                    continue
                nn = np.zeros(3)
                uv = np.zeros(2)
                col = np.zeros(4) if has_color else None
                for k, c in enumerate(cids):
                    corner = corners[c]
                    bk = bs[k]
                    nn += bk * np.asarray(corner[1], dtype=float)
                    uv += bk * np.asarray(corner[2], dtype=float)
                    if col is not None:
                        cc = corner[3] if corner[3] is not None else (1.0, 1.0, 1.0, 1.0)
                        arr = np.zeros(4)
                        arr[:len(cc)] = cc[:4]
                        col += bk * arr
                nlen = float(np.linalg.norm(nn))
                if nlen < MIN_NORMAL_DOT or not math.isfinite(nlen):
                    return None
                nn = nn / nlen
                if not all(math.isfinite(float(x)) for x in uv):
                    return None
                if rigid:
                    weights = ((target_bone, 1.0),)
                else:
                    wacc = {}
                    for k, c in enumerate(cids):
                        bk = bs[k]
                        for bone, weight in corners[c][4]:
                            wacc[bone] = wacc.get(bone, 0.0) + bk * float(weight)
                    items = sorted(((b, val) for b, val in wacc.items() if val > 1e-8),
                                   key=lambda pair: (-pair[1], pair[0]))[:MAX_WEIGHTS]
                    if not items:
                        return None
                    total = sum(val for _b, val in items)
                    if total <= 1e-8 or not math.isfinite(total):
                        return None
                    weights = tuple((b, float(val / total)) for b, val in items)
                    if dominant_bone(weights) != target_bone:
                        return None
                color = None
                if col is not None:
                    if not all(math.isfinite(float(x)) for x in col):
                        return None
                    color = tuple(float(x) for x in col)
                updates.append((tid, cid, node, tuple(float(x) for x in nn),
                                (float(uv[0]), float(uv[1])), color, weights))
        return updates

    heap = []
    for (u, v) in edge_tris:
        if u == v:
            continue
        cost, _x = edge_plan(u, v)
        heapq.heappush(heap, (cost, u, v))

    while live > target and heap:
        cost, u, v = heapq.heappop(heap)
        if not (alive_node[u] and alive_node[v]):
            continue
        if not edge_alive_tids(u, v):
            continue
        if edge_locked(u, v):
            continue
        killed = [tid for tid in node_tris[u] if alive_tri[tid] and v in tri_ps_now(tid)]
        if not killed or (not relaxed and len(killed) != 2):
            continue
        if relaxed:
            if live - len(killed) < max(1, target):
                continue
            delta = [0] * len(group_sets)
            if group_sets:
                killed_set = set(killed)
                target_bone = node_bone[v]
                for tid in killed:
                    for gi in tri_keeps(tid):
                        delta[gi] -= 1
                for tid in node_tris[u] | node_tris[v]:
                    if not alive_tri[tid] or tid in killed_set:
                        continue
                    before = tri_keeps(tid)
                    after = tri_keeps(tid, {u: target_bone, v: target_bone})
                    for gi in before:
                        delta[gi] -= 1
                    for gi in after:
                        delta[gi] += 1
                if any(group_live[gi] + delta[gi] < group_floors.get(gi, 0)
                       for gi in range(len(group_sets))):
                    continue
        else:
            comp = comp_of_tri[killed[0]]
            if live_comp[comp] - len(killed) < comp_budget[comp]:
                continue
            if not (node_manifold(u) and node_manifold(v)):
                continue
            if not link_condition_ok(u, v):
                continue
        cost_now, pos = edge_plan(u, v)
        if abs(cost - cost_now) > 1e-6 * max(1.0, abs(cost)):
            continue  # stale heap entry: quadrics changed
        updates = plan_collapse(u, v, pos, killed)
        if updates is None and relaxed:
            # The optimal point can sit far outside a neighbouring triangle, so the UV chart
            # check rejects it. On a tight budget, try the edge ends and the midpoint before
            # giving up on this edge; every other check (orientation, area) still applies.
            pa, pb = nodes_pos[u], nodes_pos[v]
            for alt in (pa, pb, (pa + pb) * 0.5):
                updates = plan_collapse(u, v, alt, killed)
                if updates is not None:
                    pos = alt
                    break
        if updates is None:
            continue
        w = np.asarray(pos, dtype=float)
        # Remove killed triangles from the graph.
        for tid in killed:
            alive_tri[tid] = False
            live -= 1
            live_comp[comp_of_tri[tid]] -= 1
            tc = tri_corners[tid]
            ps = [corners[c][0] for c in tc]
            for cid in tc:
                node_tris[corners[cid][0]].discard(tid)
            for x, y in ((ps[0], ps[1]), (ps[1], ps[2]), (ps[2], ps[0])):
                key = _ek(x, y)
                s = edge_tris.get(key)
                if s is not None:
                    s.discard(tid)
                    if not s:
                        del edge_tris[key]
        affected = [tid for tid in (node_tris[u] | node_tris[v]) if alive_tri[tid]]
        for tid in affected:
            tc = tri_corners[tid]
            ps = (corners[tc[0]][0], corners[tc[1]][0], corners[tc[2]][0])
            for x, y in ((ps[0], ps[1]), (ps[1], ps[2]), (ps[2], ps[0])):
                key = _ek(x, y)
                s = edge_tris.get(key)
                if s is not None:
                    s.discard(tid)
                    if not s:
                        del edge_tris[key]
        updates_by_cid = {cid: (node, nn, uv, col, nw)
                          for (_tid, cid, node, nn, uv, col, nw) in updates}
        for tid in affected:
            for cid in tri_corners[tid]:
                node = corners[cid][0]
                if node == u or node == v:
                    up = updates_by_cid.get(cid)
                    if up is None:
                        raise MeshValidationError(
                            f"internal error: triangle {tid} has no collapse update for corner {cid}")
                    old_node, nn, uv, col, nw = up
                    corners[cid] = (v, nn, uv, col, nw, corners[cid][5])
                    if old_node == u:
                        node_tris[u].discard(tid)
                    node_tris[v].add(tid)
        nodes_pos[v] = w
        alive_node[u] = False
        node_tris[u].clear()
        Q[v] += Q[u]
        if relaxed:
            for gi, d in enumerate(delta):
                group_live[gi] += d
        for tid in affected:
            tc = tri_corners[tid]
            ps = (corners[tc[0]][0], corners[tc[1]][0], corners[tc[2]][0])
            for x, y in ((ps[0], ps[1]), (ps[1], ps[2]), (ps[2], ps[0])):
                edge_tris.setdefault(_ek(x, y), set()).add(tid)
        for x in neighbors_now(v):
            if alive_node[x]:
                c1, _x = edge_plan(x, v)
                a, b = (x, v) if x < v else (v, x)
                heapq.heappush(heap, (c1, a, b))

    if relaxed and live > target:
        # The heap can run out above the target when every remaining edge is locked by a
        # protected floor or would flip a triangle. Drop the least important leftover
        # triangles that no protected floor needs (small open pieces and seam triangles),
        # smallest area first, until the budget is met. Keep at least one triangle.
        stop = max(1, target)
        removable = []
        for tid in range(len(tri_corners)):
            if not alive_tri[tid]:
                continue
            keeps = tri_keeps(tid)
            if any(group_live[gi] - 1 < group_floors.get(gi, 0) for gi in keeps):
                continue
            a, b, c = (nodes_pos[n] for n in tri_ps_now(tid))
            area = 0.5 * float(np.linalg.norm(np.cross(b - a, c - a)))
            removable.append((len(keeps), area, tid))
        removable.sort()
        for _keeps, _area, tid in removable:
            if live <= stop:
                break
            for gi in tri_keeps(tid):
                group_live[gi] -= 1
            alive_tri[tid] = False
            live -= 1
            live_comp[comp_of_tri[tid]] -= 1
            for cid in tri_corners[tid]:
                node_tris[corners[cid][0]].discard(tid)

    # Rebuild each mesh from the surviving triangles.
    keep = []
    duplicate_seen = {}
    for tid in range(len(tri_corners)):
        if not alive_tri[tid]:
            continue
        ps = tri_ps_now(tid)
        if len(set(ps)) != 3:
            continue
        a, b, c = (nodes_pos[n] for n in ps)
        cr = np.cross(b - a, c - a)
        if float(np.dot(cr, cr)) <= 1e-12:
            continue
        mi = tri_mesh[tid]
        key = tuple(sorted(ps))
        seen = duplicate_seen.setdefault(mi, set())
        if key in seen:
            continue
        seen.add(key)
        keep.append(tid)

    per_mesh = {}
    final_comp = [0] * ncomp
    for tid in keep:
        per_mesh.setdefault(tri_mesh[tid], []).append(tid)
        final_comp[comp_of_tri[tid]] += 1

    new_meshes = []
    new_mesh_index = {}
    for mi, mesh in enumerate(meshes_in):
        tids = per_mesh.get(mi)
        if not tids:
            continue
        local = {}
        positions = []
        corners_out = []
        tris_out = []
        for tid in tids:
            out_tri = []
            for cid in tri_corners[tid]:
                node, normal, uv, color, weights, src = corners[cid]
                li = local.get(node)
                if li is None:
                    li = local[node] = len(positions)
                    positions.append(tuple(float(x) for x in nodes_pos[node]))
                ci = len(corners_out)
                corners_out.append(Corner(li, normal, uv, weights, color, src))
                out_tri.append(ci)
            tris_out.append(tuple(out_tri))
        mesh.positions = positions
        mesh.corners = corners_out
        mesh.triangles = tris_out
        mesh.bone_groups = HalfEdgeTopology(mesh).bone_groups()
        new_mesh_index[mi] = len(new_meshes)
        new_meshes.append(mesh)
    meshes_in[:] = new_meshes

    validate_model_meshes(meshes_in)

    parts = []
    for c in range(ncomp):
        share = comp_share[c]
        final = final_comp[c]
        start = comp_count[c]
        if share > 0:
            lost = final < min(start, share)
        else:
            lost = final < start
        parts.append(PartReport(new_mesh_index.get(comp_mesh[c], -1), comp_material[c], start, final,
                                share, comp_budget[c], c in protected_set, lost))
    return SimplifyReport(len(tri_corners), sum(final_comp), target, parts)
