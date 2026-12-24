"""Strict reader for Source vertex files (.vvd) and per-LOD vertex layouts.

The fixup table is read as mesh-by-mesh, per-LOD records. For a chosen root LOD the
layout contains only the records at that LOD or coarser, exactly like studio.h's
Studio_LoadVertexes. Without fixups the raw vertex pool is already in mesh order.
"""

import struct
from dataclasses import dataclass

from .errors import SourceFormatError, f32s, need

VVD_VERSION = 4
MAX_LODS = 8
VERTEX_SIZE = 48
FIXUP_SIZE = 12
MAX_FIXUPS = 1_000_000
MAX_VERTICES = 4_000_000


@dataclass(frozen=True)
class VvdVertex:
    pos: tuple
    normal: tuple
    uv: tuple
    bones: tuple
    weights: tuple


@dataclass(frozen=True)
class VvdFixup:
    lod: int
    source_vertex_id: int
    num_vertices: int


@dataclass(frozen=True)
class VvdLodLayout:
    """Raw vertex indices in engine load order and per-mesh (offset, count) ranges."""
    order: tuple
    ranges: dict


class VvdFile:
    def __init__(self, path, version, checksum, num_lods, num_lod_vertices, fixups, vertices):
        self.path = path
        self.version = version
        self.checksum = checksum
        self.num_lods = num_lods
        self.num_lod_vertices = num_lod_vertices
        self.fixups = fixups
        self.vertices = vertices
        self._groups = None

    def _group_fixups(self, mdl):
        if self._groups is not None:
            return self._groups
        slots = []
        for bp in mdl.bodyparts:
            for model in bp.models:
                for mesh in model.meshes:
                    slots.append((bp.index, model.index, mesh))
        nonneg = [f for f in self.fixups if f.lod >= 0]
        pos = 0
        groups = {}
        for bp_i, model_i, mesh in slots:
            key = (bp_i, model_i, mesh.index)
            if mesh.num_vertices == 0:
                groups[key] = ()
                continue
            # Records for one mesh run from the coarsest LOD down to LOD 0.
            # Each record holds only the vertices added at that LOD, so the
            # counts over all records of the mesh add up to its vertex count.
            recs = []
            total = 0
            while pos < len(nonneg) and total < mesh.num_vertices:
                f = nonneg[pos]
                if f.lod >= self.num_lods:
                    raise SourceFormatError(
                        f"{self.path}: VVD fixup for mesh {key} uses LOD {f.lod} but the file has {self.num_lods} LOD(s)")
                if recs and f.lod >= recs[-1].lod:
                    raise SourceFormatError(
                        f"{self.path}: VVD fixup records for mesh {key} are not in descending LOD order")
                if f.num_vertices <= 0:
                    raise SourceFormatError(
                        f"{self.path}: VVD fixup for mesh {key} has no vertices")
                recs.append(f)
                total += f.num_vertices
                pos += 1
            if not recs or total != mesh.num_vertices:
                raise SourceFormatError(
                    f"{self.path}: VVD fixup records for mesh {key} cover {total} vertices, "
                    f"the MDL mesh has {mesh.num_vertices}")
            groups[key] = tuple(recs)
        if pos != len(nonneg):
            raise SourceFormatError(
                f"{self.path}: VVD fixup table has {len(nonneg) - pos} extra record(s) after the mesh list")
        self._groups = groups
        return groups

    def layout_for_lod(self, mdl, lod):
        """Returns the exact vertex layout and mesh ranges for a root LOD."""
        if not isinstance(lod, int) or lod < 0 or lod >= MAX_LODS:
            raise SourceFormatError(f"{self.path}: invalid LOD {lod} requested from VVD")
        if lod >= self.num_lods:
            raise SourceFormatError(f"{self.path}: LOD {lod} is outside the {self.num_lods} LOD(s) in the VVD header")
        if not self.fixups:
            order = tuple(range(len(self.vertices)))
            ranges = {}
            for bp in mdl.bodyparts:
                for model in bp.models:
                    base = model.vertex_base
                    for mesh in model.meshes:
                        off = base + mesh.vertex_offset
                        if off < 0 or off + mesh.num_vertices > len(order):
                            raise SourceFormatError(
                                f"{self.path}: mesh {bp.index}/{model.index}/{mesh.index} vertex range "
                                f"{off}..{off + mesh.num_vertices} is outside the {len(order)} raw vertices")
                        ranges[(bp.index, model.index, mesh.index)] = (off, mesh.num_vertices)
            return VvdLodLayout(order, ranges)

        groups = self._group_fixups(mdl)
        order = []
        ranges = {}
        for bp in mdl.bodyparts:
            for model in bp.models:
                for mesh in model.meshes:
                    key = (bp.index, model.index, mesh.index)
                    recs = groups.get(key, ())
                    start = len(order)
                    for f in recs:
                        if f.lod < lod:
                            continue
                        order.extend(range(f.source_vertex_id, f.source_vertex_id + f.num_vertices))
                    ranges[key] = (start, len(order) - start)
        return VvdLodLayout(tuple(order), ranges)

    def vertex(self, layout, key, orig_id):
        if key not in layout.ranges:
            raise SourceFormatError(f"{self.path}: mesh {key} is not part of this vertex layout")
        offset, count = layout.ranges[key]
        if not 0 <= orig_id < count:
            raise SourceFormatError(
                f"{self.path}: mesh {key} vertex id {orig_id} is outside its range of {count} vertices")
        return self.vertices[layout.order[offset + orig_id]]


def _read_vertex(data, offset, path, index, num_bones):
    need(data, offset, VERTEX_SIZE, path, f"vertex {index}")
    weights = f32s(data, offset, 3, path, f"vertex {index} bone weights")
    bone_bytes = data[offset + 12:offset + 15]
    raw_count = data[offset + 15]
    if raw_count > 3:
        raise SourceFormatError(f"{path}: vertex {index} claims {raw_count} bones (the limit is 3)")
    pos = f32s(data, offset + 16, 3, path, f"vertex {index} position")
    normal = f32s(data, offset + 28, 3, path, f"vertex {index} normal")
    uv = f32s(data, offset + 40, 2, path, f"vertex {index} UV")
    count = raw_count or 1
    if raw_count == 0:
        w = [1.0, 0.0, 0.0]
        bones = [0, 0, 0]
    else:
        w = list(weights[:count])
        if any(v < -1e-6 or v > 1.0 + 1e-6 for v in w):
            raise SourceFormatError(f"{path}: vertex {index} has a weight outside 0..1")
        bones = [bone_bytes[k] for k in range(count)]
        total = sum(w)
        if total <= 1e-12:
            w = [1.0, 0.0, 0.0]
            bones = [0, 0, 0]
        else:
            w = [v / total for v in w]
        w = w + [0.0] * (3 - len(w))
        bones = bones + [0] * (3 - len(bones))
    if num_bones is not None:
        limit = max(1, num_bones)
        for b in bones[:count]:
            if b >= limit:
                raise SourceFormatError(
                    f"{path}: vertex {index} follows bone {b}, but the MDL has {num_bones} bone(s)")
    return VvdVertex(pos, normal, uv, tuple(bones), tuple(w))


def read_vvd(data, path="<vvd>", checksum=None, num_bones=None):
    """Parses a VVD buffer together with the MDL checksum and bone count when given."""
    if data is None:
        raise SourceFormatError(f"{path}: missing VVD data")
    if len(data) < 64 or bytes(data[:4]) != b"IDSV":
        raise SourceFormatError(f"{path}: not a vertex file (missing IDSV magic or short header)")
    version = struct.unpack_from("<i", data, 4)[0]
    if version != VVD_VERSION:
        raise SourceFormatError(f"{path}: unsupported VVD version {version} (expected {VVD_VERSION})")
    file_checksum = struct.unpack_from("<i", data, 8)[0]
    if checksum is not None and file_checksum != checksum:
        raise SourceFormatError(
            f"{path}: VVD checksum {file_checksum} does not match the MDL checksum {checksum}")
    num_lods = struct.unpack_from("<i", data, 12)[0]
    if not 1 <= num_lods <= MAX_LODS:
        raise SourceFormatError(f"{path}: VVD LOD count {num_lods} is out of range")
    num_lod_vertices = struct.unpack_from("<8i", data, 16)
    previous = None
    for i, count in enumerate(num_lod_vertices[:num_lods]):
        if count < 0 or count > MAX_VERTICES:
            raise SourceFormatError(f"{path}: VVD LOD {i} vertex count {count} is out of range")
        if previous is not None and count > previous:
            raise SourceFormatError(f"{path}: VVD LOD vertex counts are not non-increasing")
        previous = count
    if num_lod_vertices[0] <= 0:
        raise SourceFormatError(f"{path}: VVD has no vertices")
    num_fixups, fixup_start, vertex_start = struct.unpack_from("<3i", data, 48)
    if num_fixups < 0 or num_fixups > MAX_FIXUPS:
        raise SourceFormatError(f"{path}: VVD fixup count {num_fixups} is out of range")
    if vertex_start < 64 or vertex_start > len(data):
        raise SourceFormatError(f"{path}: VVD vertex data offset {vertex_start} is out of range")
    available = (len(data) - vertex_start) // VERTEX_SIZE
    if available <= 0:
        raise SourceFormatError(f"{path}: VVD has no room for vertex data")

    fixups = []
    raw_needed = num_lod_vertices[0]
    if num_fixups:
        if fixup_start < 64 or fixup_start > len(data):
            raise SourceFormatError(f"{path}: VVD fixup table offset {fixup_start} is out of range")
        need(data, fixup_start, num_fixups * FIXUP_SIZE, path, "VVD fixup table")
        raw_needed = 0
        for i in range(num_fixups):
            lod, source, count = struct.unpack_from("<3i", data, fixup_start + i * FIXUP_SIZE)
            if lod < -1 or lod >= MAX_LODS:
                raise SourceFormatError(f"{path}: VVD fixup {i} has invalid LOD {lod}")
            if source < 0 or count < 0 or source + count > available:
                raise SourceFormatError(
                    f"{path}: VVD fixup {i} range {source}..{source + count} is outside the {available} stored vertices")
            fixups.append(VvdFixup(lod, source, count))
            raw_needed = max(raw_needed, source + count)
        # The engine copies each LOD's records into an array bounded by numLODVertexes.
        for lod in range(num_lods):
            total = sum(f.num_vertices for f in fixups if 0 <= f.lod and f.lod >= lod)
            if total > num_lod_vertices[lod]:
                raise SourceFormatError(
                    f"{path}: VVD fixups need {total} vertices at LOD {lod}, header allows {num_lod_vertices[lod]}")
        if raw_needed <= 0 or not any(f.lod >= 0 and f.num_vertices > 0 for f in fixups):
            raise SourceFormatError(f"{path}: VVD fixup table contains no usable vertices")

    need(data, vertex_start, raw_needed * VERTEX_SIZE, path, "VVD vertex block")
    if fixups:
        referenced = {idx for f in fixups if f.lod >= 0
                      for idx in range(f.source_vertex_id, f.source_vertex_id + f.num_vertices)}
    else:
        referenced = set(range(raw_needed))
    vertices = tuple(_read_vertex(data, vertex_start + i * VERTEX_SIZE, path, i,
                                  num_bones if i in referenced else None)
                     for i in range(raw_needed))
    return VvdFile(path, version, file_checksum, num_lods, tuple(num_lod_vertices), tuple(fixups), vertices)
