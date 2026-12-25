#!/usr/bin/env python3
"""Tests for the canonical mesh core (rewrite phase 3): corner attributes, shared positions,
half-edge topology, validation, topology-safe simplification, weight interpolation, per-part
budgets, reports and the loader/legacy adapters.

Run from the retcons-mod folder:
    python3 tools/tests/test_mesh_core.py
"""

import copy
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from bspconv import models  # noqa: E402
from bspconv.model import (  # noqa: E402
    CanonicalMesh,
    Corner,
    HalfEdgeTopology,
    MeshValidationError,
    dominant_bone,
    from_studio_model,
    load_canonical,
    load_canonical_lods,
    normalize_weights,
    simplify_model,
    validate_mesh,
    validate_model_meshes,
)
from studio_fixtures import (  # noqa: E402
    MemoryFS,
    add_fixture,
    box_mesh,
    check,
    part,
    validate_model,
)


def expect_mesh_error(fn, label, text=None):
    try:
        fn()
    except MeshValidationError as exc:
        if text is not None:
            check(text.lower() in str(exc).lower(), f"{label}: unexpected message: {exc}")
        return exc
    raise AssertionError(f"{label}: expected MeshValidationError")


def corner(position, normal=(0.0, 0.0, 1.0), uv=(0.0, 0.0), weights=((0, 1.0),), src=0):
    return Corner(position, normal, uv, weights, None, src)


def mesh_from_triangles(positions, triangles, material="test/mesh"):
    mesh = CanonicalMesh(material, body_part="body", lod=0)
    mesh.positions = list(positions)
    for tri in triangles:
        base = len(mesh.corners)
        for pi in tri:
            mesh.corners.append(corner(pi, uv=(float(pi), 0.0), src=pi))
        mesh.triangles.append((base, base + 1, base + 2))
    return mesh


def quad_mesh():
    return mesh_from_triangles(
        [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0)],
        [(0, 1, 2), (1, 3, 2)],
    )


def curved_mesh(n=12, bone_split=False):
    mesh = CanonicalMesh("test/curved", body_part="body", lod=0)
    pos = {}

    def make_corner(i, j):
        x = -50.0 + 100.0 * i / n
        y = -50.0 + 100.0 * j / n
        z = 8.0 * math.cos(x * 0.04) * math.cos(y * 0.04)
        dzdx = -8.0 * 0.04 * math.sin(x * 0.04) * math.cos(y * 0.04)
        dzdy = -8.0 * 0.04 * math.cos(x * 0.04) * math.sin(y * 0.04)
        nx, ny, nz = -dzdx, -dzdy, 1.0
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        nx, ny, nz = nx / length, ny / length, nz / length
        if bone_split:
            weights = ((1, 1.0),) if i < n // 2 else ((0, 1.0),)
        else:
            w1 = 0.05 + 0.10 * (i / n)
            weights = ((0, 1.0 - w1), (1, w1))
        key = (i, j)
        pi = pos.get(key)
        if pi is None:
            pi = pos[key] = len(mesh.positions)
            mesh.positions.append((x, y, z))
        ci = len(mesh.corners)
        mesh.corners.append(corner(pi, (nx, ny, nz), ((x + 50.0) / 100.0, (y + 50.0) / 100.0),
                                   weights, src=i + j))
        return ci

    for j in range(n):
        for i in range(n):
            a = make_corner(i, j)
            b = make_corner(i + 1, j)
            c = make_corner(i, j + 1)
            d = make_corner(i + 1, j + 1)
            mesh.triangles.append((a, c, b))
            mesh.triangles.append((b, c, d))
    return mesh


def two_bone_boxes():
    model = models.StudioModel("test/boxes")
    for i, (material, x) in enumerate((("test/a", 0.0), ("test/b", 2.0))):
        box = box_mesh(material, (x, 0.0, 0.0, x + 1.0, 1.0, 1.0), 1, [1])
        mm = models.ModelMesh(material)
        mm.verts = [(v[3], v[4], v[5], v[6], v[7], v[0], v[1], v[2]) for v in box["verts"]]
        mm.tris = [tuple(t) for t in box["lods"][0]]
        mm.bones = [i] * len(mm.verts)
        mm.src = list(range(len(mm.verts)))
        model.meshes.append(mm)
    model.tris = sum(len(mesh.tris) for mesh in model.meshes)
    return from_studio_model(model)


def weighted_grid_fixture(n=12):
    verts = []
    grid = []
    for j in range(n + 1):
        row = []
        for i in range(n + 1):
            x = -50.0 + 100.0 * i / n
            y = -50.0 + 100.0 * j / n
            z = 8.0 * math.cos(x * 0.04) * math.cos(y * 0.04)
            dzdx = -8.0 * 0.04 * math.sin(x * 0.04) * math.cos(y * 0.04)
            dzdy = -8.0 * 0.04 * math.cos(x * 0.04) * math.sin(y * 0.04)
            nx, ny, nz = -dzdx, -dzdy, 1.0
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            nx, ny, nz = nx / length, ny / length, nz / length
            t = i / n
            weights = ((0, 0.5 + 0.2 * t), (1, 0.3 - 0.1 * t), (2, 0.2 - 0.1 * t))
            row.append(len(verts))
            verts.append((x, y, z, (x + 50.0) / 100.0, (y + 50.0) / 100.0, nx, ny, nz, weights))
        grid.append(row)
    tris = []
    for j in range(n):
        for i in range(n):
            a, b = grid[j][i], grid[j][i + 1]
            c, d = grid[j + 1][i], grid[j + 1][i + 1]
            tris += [(a, c, b), (b, c, d)]
    return {"material": "props/weighted_grid", "verts": verts, "lods": [tris]}


# --- Tests ----------------------------------------------------------------------------------------

def test_canonical_box_from_loader():
    fs = MemoryFS()
    path = add_fixture(fs, "canon_box", [part("prop", [box_mesh(
        "props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2, 1])])], version=44)
    lods = load_canonical_lods(fs, path)
    check(sorted(lods) == [0, 1, 2], "all three valid LODs are canonical meshes")
    counts = {lod: sum(len(mesh.triangles) for mesh in meshes) for lod, meshes in lods.items()}
    check(counts == {0: 192, 1: 48, 2: 12}, f"canonical triangle counts: {counts}")
    mesh = lods[0][0]
    check(mesh.material == "props/crate" and mesh.body_part == "prop" and mesh.lod == 0,
          "mesh keeps material, body part and LOD")
    check(mesh.bone_groups == (frozenset({0}),), "mesh keeps bone group data")
    check(len(mesh.corners) == 3 * len(mesh.triangles), "one corner per triangle vertex")
    # The box fixture has six separate face grids; welding by position shares the box edges.
    check(len(mesh.positions) == 98, f"shared box positions: {len(mesh.positions)}")
    check(len(mesh.positions) < 150, "UV seams and hard normals share positions")
    per_pos_uv = {}
    per_pos_normal = {}
    for c in mesh.corners:
        per_pos_uv.setdefault(c.position, set()).add(c.uv)
        per_pos_normal.setdefault(c.position, set()).add(c.normal)
    check(any(len(v) > 1 for v in per_pos_uv.values()), "UV seam corners sit at one position")
    check(any(len(v) > 1 for v in per_pos_normal.values()), "hard-normal corners sit at one position")
    validate_mesh(mesh)
    topo = HalfEdgeTopology(mesh)
    check(not topo.border_edges(), "a closed box has no border edges")
    check(all(topo.is_manifold_edge(u, v) for u, v in topo.edges), "box edges are manifold")
    check(all(topo.is_manifold_vertex(i) for i in range(len(mesh.positions))),
          "box vertices are manifold")
    check(len(topo.connected_parts()) == 1 and len(topo.connected_parts()[0]["triangles"]) == 192,
          "box is one connected part")


def test_halfedge_topology_and_link_condition():
    quad = quad_mesh()
    topo = HalfEdgeTopology(quad)
    check(len(topo.edges) == 5, "quad has four border edges and one inner edge")
    check(len(topo.border_edges()) == 4, "quad border edge count")
    check(topo.is_manifold_edge(1, 2) and not topo.is_border_edge(1, 2),
          "quad diagonal is an inner manifold edge")
    check(topo.link_condition(1, 2), "quad diagonal link condition")
    check(all(topo.is_manifold_vertex(i) for i in range(4)), "quad vertices are manifold")
    parts = topo.connected_parts()
    check(len(parts) == 1 and len(parts[0]["triangles"]) == 2 and len(parts[0]["nodes"]) == 4,
          "quad is one connected part")

    nonman = mesh_from_triangles(
        [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0.5, 0, 1)],
        [(0, 1, 2), (1, 0, 3), (0, 1, 4)],
    )
    topo = HalfEdgeTopology(nonman)
    check(topo.is_nonmanifold_edge(0, 1), "three triangles on one edge are non-manifold")
    check(not topo.link_condition(0, 1), "non-manifold edge fails the link condition")
    check(not topo.is_manifold_vertex(0), "non-manifold edge endpoints are not manifold vertices")

    bowtie = mesh_from_triangles(
        [(0, 0, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)],
        [(0, 1, 2), (0, 3, 4)],
    )
    topo = HalfEdgeTopology(bowtie)
    check(not topo.is_manifold_vertex(0), "two fans at one vertex are a non-manifold vertex")
    check(topo.is_manifold_vertex(1), "a normal vertex stays manifold")
    check(len(topo.connected_parts()) == 2, "bow-tie parts do not share an edge")


def test_mesh_validation_rejects_bad_data():
    base = mesh_from_triangles([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    validate_mesh(base)
    validate_model_meshes([base])

    bad = copy.deepcopy(base)
    bad.corners[0].position = 7
    expect_mesh_error(lambda: validate_mesh(bad), "corner position out of range", "position")

    bad = copy.deepcopy(base)
    bad.positions[1] = (float("nan"), 0.0, 0.0)
    expect_mesh_error(lambda: validate_mesh(bad), "non-finite position", "non-finite")

    bad = copy.deepcopy(base)
    bad.corners[1].normal = (0.0, 0.0, 0.0)
    expect_mesh_error(lambda: validate_mesh(bad), "zero normal", "normal")

    bad = copy.deepcopy(base)
    bad.corners[1].uv = (float("inf"), 0.0)
    expect_mesh_error(lambda: validate_mesh(bad), "non-finite UV", "non-finite")

    bad = copy.deepcopy(base)
    bad.corners[0].weights = ((0, 0.5),)
    expect_mesh_error(lambda: validate_mesh(bad), "weights do not sum to one", "add up")

    bad = copy.deepcopy(base)
    bad.corners[0].weights = ((0, 0.5), (0, 0.5))
    expect_mesh_error(lambda: validate_mesh(bad), "duplicate bone weight", "twice")

    bad = copy.deepcopy(base)
    bad.corners[0].weights = ((0, 0.4), (1, 0.3), (2, 0.2), (3, 0.1))
    expect_mesh_error(lambda: validate_mesh(bad), "too many weights", "1 to 3")

    bad = copy.deepcopy(base)
    bad.triangles = [(0, 1, 9)]
    expect_mesh_error(lambda: validate_mesh(bad), "triangle corner out of range", "outside")

    bad = copy.deepcopy(base)
    bad.corners[1].position = 0
    expect_mesh_error(lambda: validate_mesh(bad), "triangle repeats a position", "twice")

    bad = copy.deepcopy(base)
    bad.positions[2] = (0.5, 0.0, 0.0)
    expect_mesh_error(lambda: validate_mesh(bad), "zero-area triangle", "zero area")

    bad = copy.deepcopy(base)
    for i in range(3):
        bad.corners.append(copy.deepcopy(base.corners[i]))
    bad.triangles.append((3, 4, 5))
    expect_mesh_error(lambda: validate_mesh(bad), "duplicate triangle", "duplicates")

    bad = copy.deepcopy(base)
    bad.material = ""
    expect_mesh_error(lambda: validate_mesh(bad), "missing material", "material")

    expect_mesh_error(lambda: validate_model_meshes([base], expected_count=2),
                      "wrong material count", "materials")
    expect_mesh_error(lambda: validate_model_meshes([base], expected_materials=["test/other"]),
                      "wrong material name", "materials")
    expect_mesh_error(lambda: validate_model_meshes([]), "empty model", "no meshes")

    # Weight helper: top three bones survive and normalise; bad input raises.
    w = normalize_weights([(0, 0.4), (1, 0.3), (2, 0.2), (3, 0.1)])
    check(len(w) == 3 and [b for b, _ in w] == [0, 1, 2], "weakest bone is dropped")
    check(abs(sum(x for _, x in w) - 1.0) < 1e-6, "kept weights are normalised")
    check(abs(w[0][1] - 4.0 / 9.0) < 1e-6, "kept weight ratio is 4:3:2")
    check(dominant_bone(((2, 0.4), (1, 0.4), (0, 0.2))) == 1,
          "dominant bone tie picks the lower bone index")
    expect_mesh_error(lambda: normalize_weights([(0, 0.0), (1, 0.0)]),
                      "no positive weights", "positive")
    expect_mesh_error(lambda: normalize_weights([(0, 1.0), (1, -0.1)]),
                      "negative weight", "negative")
    expect_mesh_error(lambda: normalize_weights([(0, float("nan"))]),
                      "non-finite weight", "non-finite")


def test_attribute_interpolation_and_real_skin_weights():
    mesh = curved_mesh(12)
    check(len(mesh.triangles) == 288, "curved grid start triangle count")
    mesh.bone_groups = HalfEdgeTopology(mesh).bone_groups()
    report = simplify_model([mesh], 160)
    check(report.start_tris == 288 and report.final_tris <= 160 and report.final_tris > 0,
          f"curved grid reduced to {report.final_tris}")
    check(len(report.parts) == 1 and report.parts[0].start_tris == 288
          and report.parts[0].final_tris == report.final_tris and report.parts[0].share == 160,
          "one connected part keeps its fair share")
    validate_model_meshes([mesh], expected_count=1)

    original = set((round(-50.0 + 100.0 * i / 12, 3), round(-50.0 + 100.0 * j / 12, 3))
                   for i in range(13) for j in range(13))
    moved = [p for p in mesh.positions if (round(p[0], 3), round(p[1], 3)) not in original]
    check(len(moved) > 0, "simplification places vertices at new points")
    max_uv_error = 0.0
    max_weight_error = 0.0
    multi = 0
    for c in mesh.corners:
        p = mesh.positions[c.position]
        max_uv_error = max(max_uv_error, abs(c.uv[0] - (p[0] + 50.0) / 100.0),
                           abs(c.uv[1] - (p[1] + 50.0) / 100.0))
        expected_w1 = 0.05 + 0.10 * ((p[0] + 50.0) / 100.0)
        w1 = sum(w for b, w in c.weights if b == 1)
        max_weight_error = max(max_weight_error, abs(w1 - expected_w1))
        check(1 <= len(c.weights) <= 3, "corner keeps 1 to 3 source weights")
        check(abs(sum(w for _, w in c.weights) - 1.0) < 1e-3, "weights stay normalised")
        if len(c.weights) > 1:
            multi += 1
    check(max_uv_error < 0.01, f"UVs are interpolated at the new point (error {max_uv_error:.4f})")
    check(max_weight_error < 0.005,
          f"bone weights are interpolated at the new point (error {max_weight_error:.5f})")
    check(multi > 0, "real two-bone skin weights survive simplification")
    check(len(HalfEdgeTopology(mesh).border_edges()) == 48, "open border edges are kept")


def test_box_seams_survive_simplification():
    fs = MemoryFS()
    path = add_fixture(fs, "seam_box", [part("prop", [box_mesh(
        "props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2, 1])])], version=44)
    lods = load_canonical_lods(fs, path)
    mesh = lods[1][0]
    check(len(mesh.triangles) == 48, "box LOD 1 start")
    report = simplify_model(lods[1], 12)
    check(0 < report.final_tris <= 12, f"box LOD 1 reduced to {report.final_tris}")
    check(report.parts[0].final_tris == report.final_tris and report.parts[0].material == "props/crate",
          "box report matches its single part")
    validate_model_meshes([mesh], expected_count=1)
    axes = [(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
            (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)]
    for c in mesh.corners:
        align = max(abs(c.normal[0] * a[0] + c.normal[1] * a[1] + c.normal[2] * a[2]) for a in axes)
        check(align > 0.999, f"hard-normal face normal survived collapse: {c.normal}")
        check(all(math.isfinite(x) for x in c.uv), "corner UV stays finite")
        check(len(c.weights) == 1 and c.weights[0][0] == 0, "single-bone weights are kept")
    topo = HalfEdgeTopology(mesh)
    check(not topo.border_edges(), "simplified closed box stays closed")
    check(all(topo.is_manifold_edge(u, v) for u, v in topo.edges),
          "simplified closed box stays manifold")


def test_bone_seams_and_rigid_regions():
    mesh = curved_mesh(12, bone_split=True)
    mesh.bone_groups = HalfEdgeTopology(mesh).bone_groups()
    check(mesh.bone_groups and set().union(*mesh.bone_groups) == {0, 1},
          "bone groups cover both rigid bones")
    report = simplify_model([mesh], 160)
    check(report.final_tris <= 160 and report.final_tris > 0, "bone-split grid reduced")
    check(len(report.parts) == 2, "bone seam cuts the grid into two budget parts")
    validate_model_meshes([mesh], expected_count=1)
    dominant = [dominant_bone(c.weights) for c in mesh.corners]
    check(set(dominant) == {0, 1}, "both rigid bones survive simplification")
    check(all(len(c.weights) == 1 for c in mesh.corners), "rigid fixture keeps one weight per corner")
    cross = []
    for tri in mesh.triangles:
        ps = [mesh.positions[mesh.corners[c].position] for c in tri]
        ds = [dominant_bone(mesh.corners[c].weights) for c in tri]
        for k in range(3):
            if ds[k] != ds[(k + 1) % 3]:
                cross.append(math.dist(ps[k], ps[(k + 1) % 3]))
    check(cross and min(cross) > 1.0, "rigid bone seam edges are not collapsed")
    groups = HalfEdgeTopology(mesh).bone_groups()
    check(groups and set().union(*groups) == {0, 1},
          "both rigid bone groups survive simplification")


def test_per_part_budget_and_report():
    fs = MemoryFS()
    parts = [part("tool", [
        box_mesh("toolgun/body", (-1.0, -0.125, -0.125, 1.0, 0.125, 0.125), 4, [4]),
        box_mesh("toolgun/spool", (0.05, 0.05, 0.3, 0.15, 0.15, 0.4), 4, [4]),
    ])]
    path = add_fixture(fs, "report_tool", parts, version=44)
    lods = load_canonical_lods(fs, path)
    meshes = lods[0]
    check(len(meshes) == 2 and all(len(m.triangles) == 192 for m in meshes),
          "two dense parts start equal")
    report = simplify_model(meshes, 120)
    check(report.start_tris == 384 and report.final_tris <= 120, "total budget is met")
    check(len(report.parts) == 2, "one report entry per connected part")
    by_mat = {p.material: p for p in report.parts}
    body, spool = by_mat["toolgun/body"], by_mat["toolgun/spool"]
    check(body.share > spool.share, "large body gets a larger fair share than the small spool")
    check(spool.final_tris < body.final_tris, "small dense spool does not take the body's budget")
    check(spool.final_tris <= 60, f"spool kept at most 60 triangles: {spool.final_tris}")
    check(body.final_tris >= 60, f"body keeps its shape: {body.final_tris}")
    check(report.final_tris == sum(p.final_tris for p in report.parts), "part totals add up")
    for p in report.parts:
        expected_lost = p.final_tris < min(p.start_tris, p.share) if p.share > 0 else p.final_tris < p.start_tris
        check(p.lost_over_share == expected_lost, "lost_over_share matches final vs share")
    check(report.over_share == [p for p in report.parts if p.lost_over_share],
          "over_share lists every part that lost more than its share")
    check(all(0 <= p.mesh_index < len(meshes) for p in report.parts),
          "report mesh_index points into the resulting meshes")
    check({m.material for m in meshes} == {"toolgun/body", "toolgun/spool"},
          "expected materials survive simplification")
    validate_model_meshes(meshes, expected_count=2)

    # Two equal parts pushed below the fair share: the report flags the starved part.
    meshes = two_bone_boxes()
    report = simplify_model(meshes, 10)
    check(report.final_tris == 10 and len(report.parts) == 2, "two boxes meet the shared target")
    check(sum(p.share for p in report.parts) <= 10, "fair shares fit the target")
    flagged = report.over_share
    check(len(flagged) == 1, f"exactly one part lost more than its share: {report.parts}")
    check(flagged[0].final_tris < min(flagged[0].start_tris, flagged[0].share),
          "flagged part kept fewer triangles than its share")
    check(all(p.final_tris >= min(p.share, 4) for p in report.parts),
          "neither part collapses below its floor")
    validate_model_meshes(meshes, expected_materials=["test/a", "test/b"])


def test_protected_group_floor():
    meshes = two_bone_boxes()
    report = simplify_model(meshes, 14, protected_groups=[({1}, 10)])
    check(report.final_tris == 14, f"protected simplification hits its target: {report.final_tris}")
    by_mat = {p.material: p for p in report.parts}
    protected = by_mat["test/b"]
    check(protected.protected and protected.budget == 10 and protected.share == 10,
          "protected hand group keeps its floor budget")
    check(protected.final_tris >= 10 and not protected.lost_over_share,
          "protected part keeps at least its floor")
    other = by_mat["test/a"]
    check(not other.protected and other.final_tris <= 4, "unprotected part gives budget to the floor")
    validate_model_meshes(meshes, expected_materials=["test/a", "test/b"])


def test_nonmanifold_and_border_locks():
    quad = quad_mesh()
    report = simplify_model([quad], 1)
    check(report.final_tris == 2, "open border quad is not collapsed below its border")
    check(len(HalfEdgeTopology(quad).border_edges()) == 4, "quad border stays intact")
    validate_model_meshes([quad])

    nonman = mesh_from_triangles(
        [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0.5, 0, 1)],
        [(0, 1, 2), (1, 0, 3), (0, 1, 4)],
    )
    report = simplify_model([nonman], 1)
    check(report.final_tris == 3, "non-manifold edge is locked")
    topo = HalfEdgeTopology(nonman)
    check(len(topo.edge_records(0, 1)) == 3 and topo.is_nonmanifold_edge(0, 1),
          "non-manifold edge is unchanged")
    validate_model_meshes([nonman])


def test_real_model_defects_are_sanitized():
    fs = MemoryFS()
    verts = [
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0),
        (1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0),
        (0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0),
        (2.0, 0.0, 0.0, 2.0, 0.0, 0.0, 0.0, 1.0, 0),
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0),
        (1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0),
        (0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0),
    ]
    dirty = {"material": "props/dirty", "verts": verts,
             "lods": [[(0, 1, 2), (0, 1, 3), (4, 5, 6)]]}
    path = add_fixture(fs, "dirty_mesh", [part("prop", [dirty])], version=44)
    lods = load_canonical_lods(fs, path)
    check(sorted(lods) == [0], "a LOD with recoverable defects still loads")
    mesh = lods[0][0]
    check(len(mesh.triangles) == 1, "zero-area and duplicate triangles are removed")
    check(len(mesh.corners) == 3 and len(mesh.positions) == 3,
          "only corners and positions of kept triangles remain")
    check(all(abs(sum(x * x for x in c.normal) ** 0.5 - 1.0) < 1e-6 for c in mesh.corners),
          "zero normal is repaired from the triangle face")
    validate_model_meshes(lods[0], expected_count=1)
    legacy = models.load_model(fs, path, 100)
    validate_model(legacy)
    check(legacy.tris == 1, "legacy model loads the cleaned mesh")


def test_relaxed_simplifier_closes_small_boxes():
    fs = MemoryFS()
    path = add_fixture(fs, "relaxed_box", [part("prop", [box_mesh(
        "props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2, 1])])], version=44)
    lods = load_canonical_lods(fs, path)
    mesh = lods[1][0]
    check(len(mesh.triangles) == 48, "box LOD 1 starts above the relaxed target")
    report = simplify_model(lods[1], 4, relaxed=True)
    check(0 < report.final_tris <= 4, f"relaxed pass reaches a tiny box budget: {report.final_tris}")
    validate_model_meshes(lods[1], expected_count=1)


def test_relaxed_simplifier_reaches_dense_mesh_target():
    fs = MemoryFS()
    path = add_fixture(fs, "relaxed_dense", [part("prop", [box_mesh(
        "props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 8, [8, 4])])], version=44)
    lods = load_canonical_lods(fs, path)
    check(len(lods[0][0].triangles) == 768, "dense box starts at 768 triangles")
    report = simplify_model(lods[0], 4, relaxed=True)
    check(report.final_tris == 4, f"relaxed pass reaches a tiny dense box budget: {report.final_tris}")
    validate_model_meshes(lods[0], expected_count=1)
    # A one-triangle budget must not empty the model.
    lods = load_canonical_lods(fs, path)
    report = simplify_model(lods[0], 1, relaxed=True)
    check(report.final_tris == 1, f"relaxed pass keeps one triangle: {report.final_tris}")
    validate_model_meshes(lods[0], expected_count=1)


def test_loader_multiweight_and_legacy_adapter():
    fs = MemoryFS()
    verts = [
        (-1.0, -1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, ((0, 0.5), (1, 0.3), (2, 0.2))),
        (1.0, -1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, ((0, 0.7), (1, 0.3))),
        (-1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, ((0, 1.0),)),
        (1.0, 1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, ((0, 0.6), (2, 0.4))),
    ]
    mesh = {"material": "props/weighted", "verts": verts, "lods": [[(0, 1, 2), (1, 3, 2)]]}
    path = add_fixture(fs, "weighted_quad", [part("body", [mesh])], version=44,
                       bones=[{"name": "b0", "parent": -1}, {"name": "b1", "parent": 0},
                              {"name": "b2", "parent": 0}])
    lods = load_canonical_lods(fs, path)
    cmesh = lods[0][0]
    check(len(cmesh.corners) == 6, "six corners")
    check([len(c.weights) for c in cmesh.corners] == [3, 2, 1, 2, 2, 1],
          "VVD vertex weights keep up to three bones")
    w = cmesh.corners[0].weights
    check([b for b, _ in w] == [0, 1, 2], "three-bone order keeps strongest first")
    check(abs(w[0][1] - 0.5) < 1e-5 and abs(w[1][1] - 0.3) < 1e-5 and abs(w[2][1] - 0.2) < 1e-5,
          "three-bone weights are normalised from the VVD")
    check(cmesh.bone_groups == (frozenset({0}),), "dominant bone groups are recorded")

    meshes, report, info = load_canonical(fs, path, 100)
    check(report is None and info["lod"] == 0 and len(meshes) == 1,
          "a mesh inside budget loads without simplification")
    legacy = models.load_model(fs, path, 100)
    validate_model(legacy)
    check(legacy.tris == 2 and all(set(m.bones) == {0} for m in legacy.meshes),
          "legacy output uses the dominant rigid bone")

    grid_path = add_fixture(fs, "weighted_grid", [part("body", [weighted_grid_fixture()])],
                            version=44, bones=[{"name": "b0", "parent": -1},
                                               {"name": "b1", "parent": 0},
                                               {"name": "b2", "parent": 0}])
    meshes, report, info = load_canonical(fs, grid_path, 160)
    check(report is not None and report.final_tris <= 160 and info["lod"] == 0,
          f"weighted grid simplified through the loader: {report.final_tris if report else None}")
    cmesh = meshes[0]
    check(len(cmesh.corners) == 3 * report.final_tris, "canonical corner count after loader simplify")
    check(any(len(c.weights) == 3 for c in cmesh.corners), "three-bone weights survive simplification")
    check(all(abs(sum(w for _, w in c.weights) - 1.0) < 1e-3 for c in cmesh.corners),
          "loader output weights stay normalised")
    validate_model_meshes(meshes, expected_count=1)
    legacy = models.load_model(fs, grid_path, 160)
    validate_model(legacy, budget=160)
    check(legacy.simplify_report is not None and legacy.simplify_report.final_tris <= 160,
          "legacy model keeps the simplification report")
    check(legacy.tris == report.final_tris, "legacy and canonical triangle counts match")


def main():
    tests = [
        test_canonical_box_from_loader,
        test_halfedge_topology_and_link_condition,
        test_mesh_validation_rejects_bad_data,
        test_attribute_interpolation_and_real_skin_weights,
        test_box_seams_survive_simplification,
        test_bone_seams_and_rigid_regions,
        test_per_part_budget_and_report,
        test_protected_group_floor,
        test_nonmanifold_and_border_locks,
        test_real_model_defects_are_sanitized,
        test_relaxed_simplifier_closes_small_boxes,
        test_relaxed_simplifier_reaches_dense_mesh_target,
        test_loader_multiweight_and_legacy_adapter,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} mesh core tests passed")


if __name__ == "__main__":
    main()
