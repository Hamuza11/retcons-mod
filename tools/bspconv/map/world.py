"""World face meshes, batches and quantized vertex packing."""

import math
import struct
from collections import defaultdict

from ..collision import leaves_touching_box
from ..geometry import build_displacement, build_face, make_ccw

MAX_BATCH_VERTS = 65535


class Batch:
    def __init__(self, mat):
        self.mat = mat
        self.cell = None  # (cell x, cell y, cell z), used to order PVS bits spatially
        self.verts = []
        self.vmap = {}
        self.indices = []
        self.clusters = set()
        self.mins = [math.inf] * 3
        self.maxs = [-math.inf] * 3


def pack_batch(b, flags, first_vertex, first_index):
    """Packs one batch as 16-byte vertices (16-bit UV, colour and position), indices and style records.

    Quantized duplicate vertices collapse to one; triangles that become degenerate are dropped.
    Returns (record_struct, vertex_bytes, index_bytes, style_records) where a style record is
    (local_vertex, colour, style, dr, dg, db)."""
    extent = max(b.maxs[k] - b.mins[k] for k in range(3))
    step = 1.0 / 16.0
    while extent / step > 32000:
        step *= 2.0
    org = [math.floor(b.mins[k] / step) * step for k in range(3)]
    us = [v[0] for v in b.verts]
    vs = [v[1] for v in b.verts]
    umin, vmin = math.floor(min(us)), math.floor(min(vs))
    urange = max(max(us) - umin, 1e-3)
    vrange = max(max(vs) - vmin, 1e-3)
    local = {}
    vert_bytes = bytearray()
    remap = [0] * len(b.verts)
    styles_out = []
    for vi, (u, v, col, x, y, z, styles) in enumerate(b.verts):
        qu = min(65535, max(0, int(round((u - umin) / urange * 32768.0))))
        qv = min(65535, max(0, int(round((v - vmin) / vrange * 32768.0))))
        qx = int(round((x - org[0]) / step))
        qy = int(round((y - org[1]) / step))
        qz = int(round((z - org[2]) / step))
        key = (qu, qv, col, qx, qy, qz, styles)
        li = local.get(key)
        if li is None:
            li = len(local)
            local[key] = li
            vert_bytes.extend(struct.pack("<2HI3hh", qu, qv, col, qx, qy, qz, 0))
            for style, dr, dg, db in styles:
                styles_out.append((li, col, style, dr, dg, db))
        remap[vi] = li
    idx = []
    src = b.indices
    for k in range(0, len(src) - 2, 3):
        a, c, d = remap[src[k]], remap[src[k + 1]], remap[src[k + 2]]
        if a == c or c == d or a == d:
            continue
        idx.extend((a, c, d))
    rec = struct.pack("<3I2H6f3f2f2f3I", first_vertex, first_index, len(idx), b.mat, flags,
                      *b.mins, *b.maxs, *org, umin, vmin, urange, vrange, int(step * 65536), 0, 0)
    return rec, bytes(vert_bytes), struct.pack(f"<{len(idx)}H", *idx), styles_out


def build_face_mesh(bsp, face, lighting, tier, offset=(0.0, 0.0, 0.0)):
    """Builds one face or displacement mesh and makes its triangles counter-clockwise."""
    if face.dispinfo >= 0:
        mesh = build_displacement(bsp, face, lighting, tier["disp_power"])
    else:
        mesh = build_face(bsp, face, lighting, tier["grid_min"], tier["grid_max"], tier["light_error"], offset)
    make_ccw(bsp, face, mesh)
    return mesh


def collect_face_clusters(bsp):
    """Maps face index -> set of leaf clusters that contain it."""
    face_clusters = defaultdict(set)
    for leaf in bsp.leafs:
        if leaf.cluster >= 0:
            for i in range(leaf.firstleafface, leaf.firstleafface + leaf.numleaffaces):
                face_clusters[bsp.leaffaces[i]].add(leaf.cluster)
    return face_clusters


def mesh_clusters(bsp, fi, model_idx, mesh, face_clusters):
    """Clusters for one built mesh: leaf faces for the world, or leaves touching its bounds."""
    clusters = face_clusters.get(fi) if model_idx == 0 else None
    if not clusters:
        xs = [v[3] for v in mesh.verts]
        ys = [v[4] for v in mesh.verts]
        zs = [v[5] for v in mesh.verts]
        leaves = []
        leaves_touching_box(bsp, bsp.models[0].headnode, (min(xs), min(ys), min(zs)),
                            (max(xs), max(ys), max(zs)), leaves)
        clusters = {bsp.leafs[l].cluster for l in leaves if bsp.leafs[l].cluster >= 0}
    return clusters


class WorldBatches:
    """Collects world and moving-entity batches, with material indices and face dedup."""

    def __init__(self, cell):
        self.cell = cell
        self.batches = {}
        self.ent_batches = defaultdict(dict)  # moving entity slot -> {material: Batch}
        self.mat_index = {}
        self.mat_list = []
        self.stats = {"faces": 0, "disp": 0, "tris": 0}

    def material(self, name, mat, texdata):
        lname = name.lower()
        mi = self.mat_index.get(lname)
        if mi is None:
            mi = len(self.mat_list)
            self.mat_index[lname] = mi
            self.mat_list.append((mat, texdata))
        return mi

    def add_face(self, mesh, fi, model_idx, mi, clusters, ent_slot=None):
        cell = self.cell
        for tri in mesh.tris:
            if ent_slot is not None:
                eb = self.ent_batches[ent_slot]
                b = eb.get(mi)
                if b is None:
                    b = eb[mi] = Batch(mi)
            else:
                cx = sum(mesh.verts[i][3] for i in tri) / 3.0
                cy = sum(mesh.verts[i][4] for i in tri) / 3.0
                cz = sum(mesh.verts[i][5] for i in tri) / 3.0
                key = (mi, int(math.floor(cx / cell)), int(math.floor(cy / cell)), int(math.floor(cz / cell)))
                b = self.batches.get(key)
                if b is None or len(b.verts) > MAX_BATCH_VERTS - 3:
                    if b is not None:
                        # Batch full: retire it under a unique key and start a fresh one.
                        self.batches[key + (len(self.batches),)] = b
                    b = Batch(mi)
                    b.cell = key[1:4]
                    self.batches[key] = b
            for li in tri:
                vk = (fi, model_idx, li)
                bi = b.vmap.get(vk)
                if bi is None:
                    bi = len(b.verts)
                    b.vmap[vk] = bi
                    v = mesh.verts[li]
                    b.verts.append(v)
                    for k in range(3):
                        b.mins[k] = min(b.mins[k], v[3 + k])
                        b.maxs[k] = max(b.maxs[k], v[3 + k])
                b.indices.append(bi)
            b.clusters |= clusters
            self.stats["tris"] += 1

    def sorted_batches(self, mat_flags):
        """Batches sorted to keep texture switches low, with translucent batches last."""
        from ..pmap import BATCH_TRANSLUCENT

        return sorted(self.batches.values(), key=lambda b: (bool(mat_flags[b.mat] & BATCH_TRANSLUCENT), b.mat,
                                                            b.mins[0], b.mins[1], b.mins[2]))
