"""Canonical mesh for the asset converter rewrite (phase 3).

A CanonicalMesh stores welded positions for topology and one corner per triangle
vertex for shading data. A corner holds a position index, a normal, a UV, an optional
colour and up to three (bone, weight) pairs. Triangles list three corner indices, so
UV seams and hard normals do not force duplicate positions or broken topology.

Every model passes through validate_mesh before any later stage uses it.
"""

import math
from dataclasses import dataclass, field

MAX_WEIGHTS = 3
WEIGHT_SUM_TOLERANCE = 1e-3
NORMAL_EPSILON = 1e-6
AREA_EPSILON = 1e-6  # minimum cross-product length of a triangle


class MeshValidationError(ValueError):
    """A canonical mesh has bad indices, non-finite data or an invalid triangle."""


@dataclass(slots=True)
class Corner:
    position: int
    normal: tuple
    uv: tuple
    weights: tuple
    color: tuple = None
    src: int = -1


@dataclass
class CanonicalMesh:
    material: str
    body_part: str = ""
    lod: int = 0
    bone_groups: tuple = ()
    positions: list = field(default_factory=list)
    corners: list = field(default_factory=list)
    triangles: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    @property
    def triangle_count(self):
        return len(self.triangles)

    def dominant_bone(self, corner_index):
        return dominant_bone(self.corners[corner_index].weights)


def dominant_bone(weights):
    """The heaviest bone in (bone, weight) pairs; a tie picks the lower bone index."""
    if not weights:
        raise MeshValidationError("vertex has no bone weights")
    return max(weights, key=lambda pair: (pair[1], -pair[0]))[0]


def normalize_weights(pairs, limit=MAX_WEIGHTS):
    """Normalizes positive (bone, weight) pairs and keeps the strongest `limit` bones."""
    acc = {}
    for bone, weight in pairs:
        if isinstance(bone, bool) or isinstance(weight, bool):
            raise MeshValidationError("bone weight is not a number")
        try:
            bone = int(bone)
            weight = float(weight)
        except (TypeError, ValueError, OverflowError):
            raise MeshValidationError("bone weight is not a number")
        if bone < 0:
            raise MeshValidationError(f"bone index {bone} is negative")
        if not math.isfinite(weight):
            raise MeshValidationError(f"bone {bone} has a non-finite weight")
        if weight <= 0.0:
            if weight < -1e-6:
                raise MeshValidationError(f"bone {bone} has a negative weight {weight}")
            continue
        acc[bone] = acc.get(bone, 0.0) + weight
    if not acc:
        raise MeshValidationError("vertex has no positive bone weights")
    items = sorted(acc.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]
    total = sum(weight for _bone, weight in items)
    if total <= 0.0 or not math.isfinite(total):
        raise MeshValidationError("bone weights do not add up")
    return tuple((bone, weight / total) for bone, weight in items)


def _finite_tuple(value, count, what):
    if not isinstance(value, (tuple, list)) or len(value) != count:
        raise MeshValidationError(f"{what} must have {count} numbers")
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise MeshValidationError(f"{what} contains a non-number")
        item = float(item)
        if not math.isfinite(item):
            raise MeshValidationError(f"{what} contains a non-finite value")
        out.append(item)
    return tuple(out)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def validate_mesh(mesh, expect_material=None):
    """Checks one canonical mesh and returns its counts. Raises MeshValidationError."""
    if not isinstance(mesh.material, str) or not mesh.material:
        raise MeshValidationError("mesh has no material name")
    if expect_material is not None and mesh.material != expect_material:
        raise MeshValidationError(f"mesh material {mesh.material!r} is not {expect_material!r}")
    positions = mesh.positions
    corners = mesh.corners
    triangles = mesh.triangles
    if not positions:
        raise MeshValidationError("mesh has no vertices")
    if not triangles:
        raise MeshValidationError("mesh has no triangles")
    clean_positions = []
    for i, pos in enumerate(positions):
        p = _finite_tuple(pos, 3, f"position {i}")
        clean_positions.append(p)
    for i, corner in enumerate(corners):
        if not isinstance(corner.position, int) or isinstance(corner.position, bool):
            raise MeshValidationError(f"corner {i} has a non-integer position index")
        if not 0 <= corner.position < len(clean_positions):
            raise MeshValidationError(
                f"corner {i} position {corner.position} is outside the {len(clean_positions)} positions")
        normal = _finite_tuple(corner.normal, 3, f"corner {i} normal")
        length = math.sqrt(normal[0] * normal[0] + normal[1] * normal[1] + normal[2] * normal[2])
        if length <= NORMAL_EPSILON:
            raise MeshValidationError(f"corner {i} normal is zero")
        _finite_tuple(corner.uv, 2, f"corner {i} UV")
        if corner.color is not None:
            if not isinstance(corner.color, (tuple, list)) or len(corner.color) not in (3, 4):
                raise MeshValidationError(f"corner {i} colour must have 3 or 4 numbers")
            _finite_tuple(corner.color, len(corner.color), f"corner {i} colour")
        weights = corner.weights
        if not isinstance(weights, (tuple, list)) or not 1 <= len(weights) <= MAX_WEIGHTS:
            raise MeshValidationError(
                f"corner {i} must have 1 to {MAX_WEIGHTS} bone weights")
        seen_bones = set()
        total = 0.0
        for pair in weights:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise MeshValidationError(f"corner {i} has a malformed bone weight")
            bone, weight = pair
            if not isinstance(bone, int) or isinstance(bone, bool) or bone < 0:
                raise MeshValidationError(f"corner {i} has an invalid bone index {bone!r}")
            if bone in seen_bones:
                raise MeshValidationError(f"corner {i} lists bone {bone} twice")
            seen_bones.add(bone)
            if isinstance(weight, bool) or not isinstance(weight, (int, float)):
                raise MeshValidationError(f"corner {i} has a non-number bone weight")
            weight = float(weight)
            if not math.isfinite(weight) or weight <= 0.0:
                raise MeshValidationError(f"corner {i} has a bad bone weight {weight}")
            total += weight
        if abs(total - 1.0) > WEIGHT_SUM_TOLERANCE:
            raise MeshValidationError(f"corner {i} bone weights add up to {total:.6f}, not 1")

    seen_triangles = {}
    for ti, tri in enumerate(triangles):
        if not isinstance(tri, (tuple, list)) or len(tri) != 3:
            raise MeshValidationError(f"triangle {ti} does not have three corner indices")
        ids = []
        for ci in tri:
            if not isinstance(ci, int) or isinstance(ci, bool):
                raise MeshValidationError(f"triangle {ti} has a non-integer corner index")
            if not 0 <= ci < len(corners):
                raise MeshValidationError(
                    f"triangle {ti} corner {ci} is outside the {len(corners)} corners")
            ids.append(ci)
        if len(set(ids)) != 3:
            raise MeshValidationError(f"triangle {ti} reuses a corner")
        pos_ids = [corners[ci].position for ci in ids]
        if len(set(pos_ids)) != 3:
            raise MeshValidationError(f"triangle {ti} uses one position twice")
        key = tuple(sorted(pos_ids))
        if key in seen_triangles:
            raise MeshValidationError(f"triangle {ti} duplicates triangle {seen_triangles[key]}")
        seen_triangles[key] = ti
        a, b, c = (clean_positions[p] for p in pos_ids)
        e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        n = _cross(e1, e2)
        if not all(math.isfinite(x) for x in n):
            raise MeshValidationError(f"triangle {ti} has a non-finite normal")
        area2 = n[0] * n[0] + n[1] * n[1] + n[2] * n[2]
        if area2 <= AREA_EPSILON * AREA_EPSILON:
            raise MeshValidationError(f"triangle {ti} has zero area")

    return {
        "material": mesh.material,
        "triangles": len(triangles),
        "corners": len(corners),
        "positions": len(positions),
    }


def sanitize_mesh(mesh):
    """Removes unusable triangles and repairs zero-length normals in place.

    Real Source models can contain repeated-position triangles, duplicate triangles or
    zero-area slivers, and some corners store a zero normal. These defects do not make the
    model unusable: bad triangles are dropped, zero normals are replaced with the face
    normal, and the remaining corners and positions are compacted. Bad indices,
    non-finite data and invalid weights still raise MeshValidationError.
    Returns the number of dropped triangles.
    """
    positions = mesh.positions
    corners = mesh.corners
    triangles = mesh.triangles
    clean_positions = []
    for i, pos in enumerate(positions):
        clean_positions.append(_finite_tuple(pos, 3, f"position {i}"))
    for i, corner in enumerate(corners):
        if not isinstance(corner.position, int) or isinstance(corner.position, bool):
            raise MeshValidationError(f"corner {i} has a non-integer position index")
        if not 0 <= corner.position < len(clean_positions):
            raise MeshValidationError(
                f"corner {i} position {corner.position} is outside the {len(clean_positions)} positions")
        normal = _finite_tuple(corner.normal, 3, f"corner {i} normal")
        _finite_tuple(corner.uv, 2, f"corner {i} UV")
        if corner.color is not None:
            if not isinstance(corner.color, (tuple, list)) or len(corner.color) not in (3, 4):
                raise MeshValidationError(f"corner {i} colour must have 3 or 4 numbers")
            _finite_tuple(corner.color, len(corner.color), f"corner {i} colour")
        corner.normal = normal

    kept = []
    seen = set()
    for ti, tri in enumerate(triangles):
        if not isinstance(tri, (tuple, list)) or len(tri) != 3:
            raise MeshValidationError(f"triangle {ti} does not have three corner indices")
        ids = []
        for ci in tri:
            if not isinstance(ci, int) or isinstance(ci, bool):
                raise MeshValidationError(f"triangle {ti} has a non-integer corner index")
            if not 0 <= ci < len(corners):
                raise MeshValidationError(
                    f"triangle {ti} corner {ci} is outside the {len(corners)} corners")
            ids.append(ci)
        if len(set(ids)) != 3:
            continue
        pos_ids = [corners[ci].position for ci in ids]
        if len(set(pos_ids)) != 3:
            continue
        key = tuple(sorted(pos_ids))
        if key in seen:
            continue
        a, b, c = (clean_positions[p] for p in pos_ids)
        e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        n = _cross(e1, e2)
        length = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2])
        if length <= AREA_EPSILON:
            continue
        seen.add(key)
        kept.append((tuple(ids), (n[0] / length, n[1] / length, n[2] / length), pos_ids))

    used_positions = {}
    new_positions = []
    new_corners = []
    new_triangles = []
    for ids, face_normal, pos_ids in kept:
        out_tri = []
        for ci, old_pi in zip(ids, pos_ids):
            pi = used_positions.get(old_pi)
            if pi is None:
                pi = used_positions[old_pi] = len(new_positions)
                new_positions.append(clean_positions[old_pi])
            corner = corners[ci]
            normal = corner.normal
            nlen = math.sqrt(normal[0] * normal[0] + normal[1] * normal[1] + normal[2] * normal[2])
            if nlen <= NORMAL_EPSILON:
                normal = face_normal
            new_corners.append(Corner(pi, normal, corner.uv, corner.weights, corner.color, corner.src))
            out_tri.append(len(new_corners) - 1)
        new_triangles.append(tuple(out_tri))
    mesh.positions = new_positions
    mesh.corners = new_corners
    mesh.triangles = new_triangles
    return len(triangles) - len(kept)


def validate_model_meshes(meshes, expected_materials=None, expected_count=None):
    """Checks every mesh of one LOD and the expected material set. Raises MeshValidationError."""
    items = list(meshes)
    if not items:
        raise MeshValidationError("model has no meshes")
    total = 0
    materials = []
    for mesh in items:
        stats = validate_mesh(mesh)
        total += stats["triangles"]
        materials.append(mesh.material)
    if total <= 0:
        raise MeshValidationError("model has no triangles")
    unique = set(materials)
    if expected_materials is not None:
        want = set(expected_materials)
        if unique != want:
            missing = sorted(want - unique)
            extra = sorted(unique - want)
            raise MeshValidationError(
                f"model materials {sorted(unique)} do not match expected {sorted(want)}"
                + (f" (missing {missing})" if missing else "")
                + (f" (extra {extra})" if extra else ""))
    if expected_count is not None and len(unique) != expected_count:
        raise MeshValidationError(
            f"model has {len(unique)} materials, expected {expected_count}")
    return {"triangles": total, "meshes": len(items), "materials": len(unique)}
