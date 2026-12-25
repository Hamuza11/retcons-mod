"""Half-edge topology over a CanonicalMesh.

Positions are the topological vertices. A corner is one triangle vertex with its own
normal, UV, colour and bone weights. Edges are keyed by an unordered position pair and
keep the triangle winding direction, so an edge with two triangles that wind the same way
is treated as non-manifold.
"""

from collections import defaultdict

from .mesh import dominant_bone


def edge_key(a, b):
    return (a, b) if a < b else (b, a)


def edge_direction(a, b):
    """+1 when a triangle edge runs a -> b in sorted key order, -1 otherwise."""
    return 1 if a < b else -1


class HalfEdgeTopology:
    def __init__(self, mesh):
        self.mesh = mesh
        self.pos_tris = [tuple(mesh.corners[c].position for c in tri) for tri in mesh.triangles]
        self.edges = {}
        self.node_tris = defaultdict(set)
        for ti, (a, b, c) in enumerate(self.pos_tris):
            for n in (a, b, c):
                self.node_tris[n].add(ti)
            for u, v in ((a, b), (b, c), (c, a)):
                key = edge_key(u, v)
                self.edges.setdefault(key, []).append((ti, edge_direction(u, v)))
        self._node_dominant = None

    def triangle_nodes(self, ti):
        return self.pos_tris[ti]

    def edge_records(self, u, v):
        return self.edges.get(edge_key(u, v), [])

    def is_border_edge(self, u, v):
        return len(self.edge_records(u, v)) == 1

    def is_nonmanifold_edge(self, u, v):
        recs = self.edge_records(u, v)
        if len(recs) > 2:
            return True
        if len(recs) == 2 and recs[0][1] == recs[1][1]:
            return True
        return False

    def is_manifold_edge(self, u, v):
        recs = self.edge_records(u, v)
        if len(recs) == 1:
            return True
        if len(recs) == 2:
            return recs[0][1] != recs[1][1]
        return False

    def border_edges(self):
        return [key for key, recs in self.edges.items() if len(recs) == 1]

    def border_nodes(self):
        nodes = set()
        for u, v in self.border_edges():
            nodes.add(u)
            nodes.add(v)
        return nodes

    def neighbors(self, node):
        out = set()
        for ti in self.node_tris.get(node, ()):
            out.update(n for n in self.pos_tris[ti] if n != node)
        return out

    def opposite_vertex(self, ti, u, v):
        for n in self.pos_tris[ti]:
            if n != u and n != v:
                return n
        raise ValueError(f"triangle {ti} does not contain edge ({u}, {v})")

    def is_manifold_vertex(self, node):
        tids = list(self.node_tris.get(node, ()))
        if not tids:
            return True
        for ti in tids:
            a, b, c = self.pos_tris[ti]
            for x, y in ((a, b), (b, c), (c, a)):
                if node in (x, y) and not self.is_manifold_edge(x, y):
                    return False
        # One fan: every triangle around the node connects to the next through an edge at the node.
        incident = defaultdict(list)
        for ti in tids:
            a, b, c = self.pos_tris[ti]
            for x, y in ((a, b), (b, c), (c, a)):
                if node in (x, y):
                    incident[edge_key(x, y)].append(ti)
        adj = {ti: set() for ti in tids}
        for recs in incident.values():
            if len(recs) == 2:
                adj[recs[0]].add(recs[1])
                adj[recs[1]].add(recs[0])
        seen = {tids[0]}
        stack = [tids[0]]
        while stack:
            ti = stack.pop()
            for other in adj[ti]:
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        return len(seen) == len(tids)

    def link_condition(self, u, v):
        """True when collapsing manifold edge (u, v) keeps the surface manifold."""
        if u == v or not self.is_manifold_edge(u, v):
            return False
        recs = self.edge_records(u, v)
        expected = {self.opposite_vertex(ti, u, v) for ti, _direction in recs}
        if len(recs) == 2 and len(expected) != 2:
            return False
        common = self.neighbors(u) & self.neighbors(v)
        common.discard(u)
        common.discard(v)
        return common == expected

    def connected_parts(self, cut_edges=()):
        """Connected triangles and nodes, optionally cut at a set of edge keys."""
        cut = set(cut_edges)
        parent = list(range(len(self.pos_tris)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for key, recs in self.edges.items():
            if key in cut:
                continue
            for k in range(1, len(recs)):
                union(recs[0][0], recs[k][0])
        parts = {}
        for ti in range(len(self.pos_tris)):
            root = find(ti)
            rec = parts.setdefault(root, {"triangles": [], "nodes": set()})
            rec["triangles"].append(ti)
            rec["nodes"].update(self.pos_tris[ti])
        return list(parts.values())

    def node_dominant_bones(self):
        """{node: dominant bone, or None when its corners disagree (a rigid bone seam node)}."""
        if self._node_dominant is not None:
            return self._node_dominant
        per_node = defaultdict(set)
        for corner in self.mesh.corners:
            per_node[corner.position].add(dominant_bone(corner.weights))
        self._node_dominant = {
            node: (next(iter(bones)) if len(bones) == 1 else None)
            for node, bones in per_node.items()
        }
        for node in range(len(self.mesh.positions)):
            self._node_dominant.setdefault(node, None)
        return self._node_dominant

    def bone_groups(self):
        """Bone islands: one frozenset of dominant bones per part cut at rigid bone seams.

        A triangle that itself crosses a seam stays in one part and adds its bones to that part.
        """
        dominant = self.node_dominant_bones()
        cut = set()
        for (u, v) in self.edges:
            bu, bv = dominant.get(u), dominant.get(v)
            if bu is None or bv is None or bu != bv:
                cut.add((u, v))
        groups = set()
        for part in self.connected_parts(cut_edges=cut):
            bones = {dominant[n] for n in part["nodes"] if dominant.get(n) is not None}
            if bones:
                groups.add(frozenset(bones))
        return tuple(sorted(groups, key=lambda g: tuple(sorted(g))))
