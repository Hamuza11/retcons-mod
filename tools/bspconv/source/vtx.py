"""Strict reader for Source optimized model files (.vtx, version 7).

Portal 2 / MDL v49 files use 33-byte strip-group and 35-byte strip headers; classic files use 25
and 27. The MDL version chooses which layout is tried first, and both are checked strictly so a
mismatched file is rejected instead of returning a partial mesh. Every LOD is validated when it
is read; a bad LOD raises SourceFormatError on its own so the loader can fall back to a valid LOD.
"""

import struct
from dataclasses import dataclass

from .errors import SourceFormatError, f32s, need

VTX_VERSION = 7
MAX_LODS = 8
MAX_BODY_PARTS = 1024
MAX_MODELS = 4096
MAX_MESHES = 65536
MAX_STRIP_GROUPS = 4096
MAX_STRIPS = 65536
MAX_INDICES = 2_000_000
MAX_TOPOLOGY_INDICES = 4_000_000
SG_CLASSIC = 25
SG_V49 = 33
STRIP_CLASSIC = 27
STRIP_V49 = 35
STRIP_IS_TRILIST = 0x01
STRIP_IS_TRISTRIP = 0x02


@dataclass(frozen=True)
class VtxMesh:
    num_strip_groups: int
    strip_group_offset: int
    offset: int


class VtxFile:
    def __init__(self, path, data, version, checksum, num_lods, num_body_parts, body_part_offset,
                 sg_size):
        self.path = path
        self.data = data
        self.version = version
        self.checksum = checksum
        self.num_lods = num_lods
        self.num_body_parts = num_body_parts
        self.body_part_offset = body_part_offset
        self.sg_size = sg_size
        self.strip_size = STRIP_V49 if sg_size == SG_V49 else STRIP_CLASSIC
        self._cache = {}

    def _bp_base(self, bp):
        if not 0 <= bp < self.num_body_parts:
            raise SourceFormatError(f"{self.path}: body part {bp} is out of range")
        bpo = self.body_part_offset + bp * 8
        need(self.data, bpo, 8, self.path, f"body part {bp} header")
        num_models, model_offset = struct.unpack_from("<2i", self.data, bpo)
        if not 0 <= num_models <= MAX_MODELS or model_offset < 0:
            raise SourceFormatError(f"{self.path}: body part {bp} has an invalid model table")
        base = bpo + model_offset
        if num_models:
            need(self.data, base, num_models * 8, self.path, f"body part {bp} models")
        return num_models, base

    def _model_base(self, bp, model):
        num_models, base = self._bp_base(bp)
        if not 0 <= model < num_models:
            raise SourceFormatError(f"{self.path}: body part {bp} has no model {model}")
        mo = base + model * 8
        num_lods, lod_offset = struct.unpack_from("<2i", self.data, mo)
        if not 0 <= num_lods <= MAX_LODS or lod_offset < 0:
            raise SourceFormatError(f"{self.path}: body part {bp} model {model} has an invalid LOD table")
        lod_base = mo + lod_offset
        if num_lods:
            need(self.data, lod_base, num_lods * 12, self.path, f"body part {bp} model {model} LODs")
        return num_lods, lod_base

    def _lod_base(self, bp, model, lod):
        num_lods, base = self._model_base(bp, model)
        if not 0 <= lod < num_lods:
            raise SourceFormatError(f"{self.path}: body part {bp} model {model} has no LOD {lod}")
        if lod >= self.num_lods:
            raise SourceFormatError(f"{self.path}: body part {bp} model {model} LOD {lod} is outside the file's {self.num_lods} LOD(s)")
        lo = base + lod * 12
        num_meshes, mesh_offset = struct.unpack_from("<2i", self.data, lo)
        f32s(self.data, lo + 8, 1, self.path, "LOD switch point")
        if not 0 <= num_meshes <= MAX_MESHES or mesh_offset < 0:
            raise SourceFormatError(f"{self.path}: body part {bp} model {model} LOD {lod} has an invalid mesh table")
        mesh_base = lo + mesh_offset
        if num_meshes:
            need(self.data, mesh_base, num_meshes * 9, self.path, f"body part {bp} model {model} LOD {lod} meshes")
        return num_meshes, mesh_base

    def _mesh(self, mesh_offset, label):
        need(self.data, mesh_offset, 9, self.path, f"{label} mesh header")
        num_sg, sg_offset = struct.unpack_from("<2i", self.data, mesh_offset)
        if not 0 <= num_sg <= MAX_STRIP_GROUPS or sg_offset < 0:
            raise SourceFormatError(f"{self.path}: {label} has an invalid strip group table")
        return VtxMesh(num_sg, sg_offset, mesh_offset)

    def _strip_group(self, mesh, index, label):
        sgo = mesh.offset + mesh.strip_group_offset + index * self.sg_size
        need(self.data, sgo, self.sg_size, self.path, f"{label} strip group {index}")
        num_verts, vert_ofs, num_indices, index_ofs, num_strips, strip_ofs, sg_flags = struct.unpack_from(
            "<6iB", self.data, sgo)
        if self.sg_size == SG_CLASSIC and (sg_flags & 0x80):
            raise SourceFormatError(
                f"{self.path}: {label} strip group {index} is marked as MDL v49 (wrong header layout)")
        if not 0 < num_verts <= 65536:
            raise SourceFormatError(f"{self.path}: {label} strip group {index} has invalid vertex count {num_verts}")
        if not 0 < num_indices <= MAX_INDICES:
            raise SourceFormatError(f"{self.path}: {label} strip group {index} has invalid index count {num_indices}")
        if not 0 < num_strips <= MAX_STRIPS:
            raise SourceFormatError(f"{self.path}: {label} strip group {index} has invalid strip count {num_strips}")
        if vert_ofs < 0 or index_ofs < 0 or strip_ofs < 0:
            raise SourceFormatError(f"{self.path}: {label} strip group {index} has a negative data offset")
        need(self.data, sgo + vert_ofs, num_verts * 9, self.path, f"{label} strip group {index} vertices")
        need(self.data, sgo + index_ofs, num_indices * 2, self.path, f"{label} strip group {index} indices")
        need(self.data, sgo + strip_ofs, num_strips * self.strip_size, self.path, f"{label} strip group {index} strips")
        if self.sg_size == SG_V49:
            topology_count, topology_ofs = struct.unpack_from("<2i", self.data, sgo + 25)
            self._check_topology(sgo, topology_count, topology_ofs, f"{label} strip group {index}")
        return sgo, num_verts, vert_ofs, num_indices, index_ofs, num_strips, strip_ofs

    def _check_topology(self, base, count, offset, label):
        if not 0 <= count <= MAX_TOPOLOGY_INDICES:
            raise SourceFormatError(f"{self.path}: {label} has invalid topology index count {count}")
        if count == 0:
            if offset != 0:
                raise SourceFormatError(f"{self.path}: {label} has a topology offset without topology indices")
            return
        if offset < 0:
            raise SourceFormatError(f"{self.path}: {label} has a negative topology offset")
        need(self.data, base + offset, count * 2, self.path, f"{label} topology indices")

    def _parse_strip(self, so, label):
        need(self.data, so, self.strip_size, self.path, f"{label} strip")
        num_indices, index_offset, num_verts, vert_offset, num_bones, flags, num_changes, change_offset = struct.unpack_from(
            "<4ihB2i", self.data, so)
        if num_indices <= 0 or index_offset < 0 or num_verts <= 0 or vert_offset < 0:
            raise SourceFormatError(f"{self.path}: {label} has invalid index or vertex counts")
        if num_bones < 0:
            raise SourceFormatError(f"{self.path}: {label} has a negative bone count")
        strip_type = flags & 0x03
        if strip_type not in (STRIP_IS_TRILIST, STRIP_IS_TRISTRIP):
            raise SourceFormatError(f"{self.path}: {label} has invalid strip flags 0x{flags:02x}")
        if num_changes < 0 or change_offset < 0:
            raise SourceFormatError(f"{self.path}: {label} has a negative bone state change count or offset")
        if num_changes:
            need(self.data, so + change_offset, num_changes * 8, self.path, f"{label} bone state changes")
        if self.strip_size == STRIP_V49:
            topology_count, topology_ofs = struct.unpack_from("<2i", self.data, so + 27)
            self._check_topology(so, topology_count, topology_ofs, label)
        return num_indices, index_offset, num_verts, vert_offset, flags

    def _validate_tables(self):
        """Checks all layout-independent tables: body parts, models, LODs and mesh headers."""
        for bp in range(self.num_body_parts):
            num_models, _ = self._bp_base(bp)
            for model in range(num_models):
                num_lods, _ = self._model_base(bp, model)
                for lod in range(num_lods):
                    num_meshes, mesh_base = self._lod_base(bp, model, lod)
                    for mi in range(num_meshes):
                        label = f"body part {bp} model {model} LOD {lod} mesh {mi}"
                        self._mesh(mesh_base + mi * 9, label)

    def _parse_lod(self, bp, model, lod):
        """Strictly parses one LOD. Raises SourceFormatError if its strip data is bad."""
        key = (bp, model, lod)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        num_meshes, mesh_base = self._lod_base(bp, model, lod)
        result = []
        for mi in range(num_meshes):
            label = f"body part {bp} model {model} LOD {lod} mesh {mi}"
            mesh = self._mesh(mesh_base + mi * 9, label)
            tris = []
            for gi in range(mesh.num_strip_groups):
                sgo, num_verts, vert_ofs, num_indices, index_ofs, num_strips, strip_ofs = \
                    self._strip_group(mesh, gi, label)
                orig = [struct.unpack_from("<H", self.data, sgo + vert_ofs + v * 9 + 4)[0]
                        for v in range(num_verts)]
                indices = struct.unpack_from(f"<{num_indices}H", self.data, sgo + index_ofs)
                if max(indices) >= num_verts:
                    raise SourceFormatError(f"{self.path}: {label} strip group {gi} index is out of range")
                for si in range(num_strips):
                    so = sgo + strip_ofs + si * self.strip_size
                    n_idx, i_ofs, n_verts, v_ofs, flags = self._parse_strip(
                        so, f"{label} strip group {gi} strip {si}")
                    if i_ofs + n_idx > num_indices:
                        raise SourceFormatError(
                            f"{self.path}: {label} strip group {gi} strip {si} indices are out of range")
                    if v_ofs + n_verts > num_verts:
                        raise SourceFormatError(
                            f"{self.path}: {label} strip group {gi} strip {si} vertices are out of range")
                    sub = indices[i_ofs:i_ofs + n_idx]
                    if flags & STRIP_IS_TRISTRIP:
                        for t in range(len(sub) - 2):
                            a, b, c = sub[t], sub[t + 1], sub[t + 2]
                            if a == b or b == c or a == c:
                                continue  # degenerate strip connector
                            if t & 1:
                                va, vb, vc = orig[b], orig[a], orig[c]
                            else:
                                va, vb, vc = orig[a], orig[b], orig[c]
                            if len({va, vb, vc}) != 3:
                                raise SourceFormatError(
                                    f"{self.path}: {label} strip {si} triangle uses a vertex twice")
                            tris.append((va, vb, vc))
                    else:
                        if n_idx % 3:
                            raise SourceFormatError(
                                f"{self.path}: {label} strip {si} triangle list length is not a multiple of 3")
                        for k in range(0, n_idx, 3):
                            va, vb, vc = orig[sub[k]], orig[sub[k + 1]], orig[sub[k + 2]]
                            if len({va, vb, vc}) != 3:
                                raise SourceFormatError(
                                    f"{self.path}: {label} strip {si} triangle uses a vertex twice")
                            tris.append((va, vb, vc))
            result.append(tuple(tris))
        self._cache[key] = tuple(result)
        return self._cache[key]

    def _check_lod_layout(self, bp, model, lod):
        """Checks one LOD's tables and strip-group bounds for layout selection. Returns mesh count."""
        num_meshes, mesh_base = self._lod_base(bp, model, lod)
        for mi in range(num_meshes):
            label = f"body part {bp} model {model} LOD {lod} mesh {mi}"
            mesh = self._mesh(mesh_base + mi * 9, label)
            for gi in range(mesh.num_strip_groups):
                self._strip_group(mesh, gi, label)
        return num_meshes

    def _probe_tree(self):
        """Checks every LOD's layout structure: (valid_lods, valid_meshes, errors).

        Strip flags, indices and triangles are validated later by _parse_lod, so bad strip content
        in one LOD does not reject the file or hide the other valid LODs.
        """
        valid_lods = valid_meshes = 0
        errors = []
        for bp in range(self.num_body_parts):
            num_models, _ = self._bp_base(bp)
            for model in range(num_models):
                num_lods, _ = self._model_base(bp, model)
                for lod in range(num_lods):
                    try:
                        meshes = self._check_lod_layout(bp, model, lod)
                    except SourceFormatError as exc:
                        errors.append(str(exc))
                        continue
                    valid_lods += 1
                    valid_meshes += meshes
        return valid_lods, valid_meshes, errors

    def lod_meshes(self, bp, model, lod):
        """Validated triangle lists per mesh for one model and LOD, as orig mesh vertex ids."""
        return [list(mesh) for mesh in self._parse_lod(bp, model, lod)]


def read_vtx(data, path="<vtx>", mdl_version=44, checksum=None):
    """Parses a VTX buffer, choosing the record layout from the version and strict validation."""
    if data is None:
        raise SourceFormatError(f"{path}: missing VTX data")
    if len(data) < 36:
        raise SourceFormatError(f"{path}: truncated VTX header")
    version = struct.unpack_from("<i", data, 0)[0]
    if version != VTX_VERSION:
        raise SourceFormatError(f"{path}: unsupported VTX version {version} (expected {VTX_VERSION})")
    file_checksum = struct.unpack_from("<i", data, 16)[0]
    if checksum is not None and file_checksum != checksum:
        raise SourceFormatError(f"{path}: VTX checksum {file_checksum} does not match the MDL checksum {checksum}")
    num_lods = struct.unpack_from("<i", data, 20)[0]
    if not 1 <= num_lods <= MAX_LODS:
        raise SourceFormatError(f"{path}: VTX LOD count {num_lods} is out of range")
    num_bp, bp_offset = struct.unpack_from("<2i", data, 28)
    if not 0 <= num_bp <= MAX_BODY_PARTS or bp_offset < 0:
        raise SourceFormatError(f"{path}: VTX header has an invalid body part table")
    if num_bp:
        need(data, bp_offset, num_bp * 8, path, "VTX body part table")
    material_offset = struct.unpack_from("<i", data, 24)[0]
    if material_offset < 0 or material_offset > len(data):
        raise SourceFormatError(f"{path}: VTX material replacement offset is out of range")

    order = (SG_V49, SG_CLASSIC) if mdl_version >= 49 else (SG_CLASSIC, SG_V49)
    errors = []
    best = None
    for sg_size in order:
        vtx = VtxFile(path, data, version, file_checksum, num_lods, num_bp, bp_offset, sg_size)
        try:
            vtx._validate_tables()
        except SourceFormatError as exc:
            errors.append(str(exc))
            continue
        valid_lods, valid_meshes, lod_errors = vtx._probe_tree()
        if not lod_errors:
            return vtx
        score = (valid_lods, valid_meshes)
        if best is None or score > best[0]:
            best = (score, vtx)
        errors.append(lod_errors[0])
    if best is None or best[0][0] == 0:
        raise SourceFormatError(
            f"{path}: VTX tree has no valid LOD for either strip-group layout " + " | ".join(errors))
    return best[1]
