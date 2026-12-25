#!/usr/bin/env python3
"""Self-test for the studio model loader (.mdl/.vvd/.vtx) and .low mesh generation.

Run from the retcons-mod folder:
    python3 tools/tests/test_models.py

It builds small synthetic Source models in memory (a weapon/viewmodel, an HL2 prop with embedded
LODs, a Portal 2 MDL v49 prop with 33/35-byte VTX headers, and a skinned ragdoll with VVD fixups)
and checks LOD choice, decimation, index bounds, triangle validity, UV/normal/bone preservation, and
the 32-byte PPAK vertex buffer layout.
"""

import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from bspconv import models  # noqa: E402


from studio_fixtures import (  # noqa: E402
    MemoryFS,
    add_fixture,
    arm_bone_table,
    arms_parts,
    box_mesh,
    check,
    part,
    quad_strip_mesh,
    validate_model,
    weapon_parts,
)


# --- Tests -----------------------------------------------------------------------------------------

def test_weapon_viewmodel():
    fs = MemoryFS()
    parts = [part("weapon", [
        box_mesh("weapon/barrel", (0.0, 0.0, 0.0, 1.2, 0.14, 0.14), 4, [4]),
        box_mesh("weapon/arms", (0.0, -0.1, -0.1, 0.35, 0.35, 0.25), 4, [4]),
    ])]
    path = add_fixture(fs, "v_weapon", parts, version=44)
    m = models.load_model(fs, path, 90)  # 384 tris -> QEM to 90
    total = validate_model(m, budget=90)
    check(m.lod == 0, "single-LOD viewmodel stays on LOD 0")
    check(total < 384, "viewmodel was decimated")
    check({mesh.material for mesh in m.meshes} == {"weapon/barrel", "weapon/arms"},
          "both weapon parts survived decimation")


def test_hl2_prop_embedded_lods():
    fs = MemoryFS()
    parts = [part("prop", [box_mesh("props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2, 1])])]
    path = add_fixture(fs, "hl2_crate", parts, version=44)
    m = models.load_model(fs, path, 100)  # LOD 0 is 192, LOD 1 is 48
    validate_model(m)
    check(m.lod == 1 and m.tris == 48, "HL2 prop picks the first embedded LOD within budget")
    m = models.load_model(fs, path, 20)  # LOD 1 is 48, LOD 2 is 12
    validate_model(m)
    check(m.lod == 2 and m.tris == 12, "HL2 prop picks the lower embedded LOD when needed")
    m = models.load_model(fs, path, 4)  # lowest embedded LOD (12) still over 1.5x budget
    total = validate_model(m, budget=4)
    check(m.lod == 2 and total < 12, "HL2 prop falls back to clean decimation when no LOD fits")


def test_portal2_prop_v49():
    fs = MemoryFS()
    meshes = [
        box_mesh("props/metal_box", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2]),
        quad_strip_mesh("props/glass", 2),
    ]
    parts = [part("prop", meshes)]
    path = add_fixture(fs, "p2_metal_box", parts, version=49, sg_split=True)

    vtx_data = fs.read(path[:-4] + ".dx90.vtx")
    vtx = models._open_vtx(vtx_data, 49)
    check(vtx is not None and vtx.sg_size == 33, "MDL v49 VTX uses 33-byte strip-group headers")
    lod1 = vtx.lod_meshes(0, 0, 1)
    # A 4-index STRIP_IS_TRISTRIP strip [0,1,2,3] becomes (0,1,2), (2,1,3) with alternating winding.
    check(lod1[1] == [(0, 1, 2), (2, 1, 3)], "triangle strip conversion keeps winding")

    m = models.load_model(fs, path, 60)  # LOD 1 is 48 + 2 = 50 tris
    validate_model(m)
    check(m.lod == 1 and m.tris == 50, "Portal 2 prop picks its fitting embedded LOD")
    check({mesh.material for mesh in m.meshes} == {"props/metal_box", "props/glass"},
          "Portal 2 prop keeps both materials")

    m = models.load_model(fs, path, 20)  # lowest LOD (50) still too big -> QEM to 20
    total = validate_model(m, budget=20)
    check(m.lod == 1 and total < 50, "Portal 2 prop low path decimates without tearing")

    # Layout mismatch: MDL version does not always match the actual VTX header width. Full-tree
    # validation must pick the layout that parses the multi-strip-group meshes.
    classic_path = add_fixture(fs, "p2_classic_headers", parts, version=49, layout="classic", sg_split=True)
    m = models.load_model(fs, classic_path, 60)
    validate_model(m)
    check(m.lod == 1 and m.tris == 50, "v49 model with classic 25-byte VTX headers falls back to 25")
    wide_path = add_fixture(fs, "v44_wide_headers", parts, version=44, layout="mdl49", sg_split=True)
    m = models.load_model(fs, wide_path, 60)
    validate_model(m)
    check(m.lod == 1 and m.tris == 50, "v44 model with MDL49 33-byte VTX headers is detected")


def test_ragdoll_fixups():
    fs = MemoryFS()
    torso = box_mesh("ragdoll/torso", (-0.4, -0.2, 0.0, 0.4, 0.8, 0.4), 4, [4, 2, 1], bone=1)
    legs = box_mesh("ragdoll/legs", (-0.3, -0.9, 0.0, 0.3, -0.1, 0.3), 4, [4, 2, 1], bone=2)
    parts = [part("torso", [torso]), part("legs", [legs])]
    path = add_fixture(fs, "ragdoll", parts, version=44, use_fixups=True)

    m = models.load_model(fs, path, 50)  # LOD 2: 12 + 12 = 24 tris
    validate_model(m)
    check(m.lod == 2 and m.tris == 24, "ragdoll picks its low embedded LOD")
    check(len(m.meshes) == 2, "ragdoll keeps both bodypart meshes")
    for mesh in m.meshes:
        if mesh.material == "ragdoll/torso":
            check(set(mesh.bones) == {1}, "torso keeps its bone weights after VVD fixups")
            check(all(-0.2 - 1e-5 <= v[6] <= 0.8 + 1e-5 for v in mesh.verts),
                  "torso vertices map to the torso vertex range")
        else:
            check(mesh.material == "ragdoll/legs", "unexpected ragdoll material")
            check(set(mesh.bones) == {2}, "legs keep their bone weights after VVD fixups")
            check(all(-0.9 - 1e-5 <= v[6] <= -0.1 + 1e-5 for v in mesh.verts),
                  "legs vertices map to the legs vertex range")

    m = models.load_model(fs, path, 10)  # LOD 2 (24) > 1.5 * 10 -> QEM to 10
    total = validate_model(m, budget=10)
    check(m.lod == 2 and total < 24, "ragdoll low path decimates cleanly with fixups")

    m = models.load_model(fs, path, 10 ** 6, force_lod=1)
    validate_model(m)
    check(m.lod == 1 and m.tris == 96, "force_lod still returns the requested valid LOD")


def test_lod_fallbacks():
    fs = MemoryFS()
    # The VTX header claims two LODs but the model has only LOD 0. The missing LOD must not be
    # read out of bounds or chosen as an empty mesh.
    single = [part("prop", [box_mesh("props/single", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4])])]
    path = add_fixture(fs, "missing_lod", single, version=44, vtx_lods=2)
    m = models.load_model(fs, path, 20)
    total = validate_model(m, budget=20)
    check(m.lod == 0 and total < 192, "missing embedded LOD falls back to LOD 0 and decimates")

    # LOD 1 has an out-of-range origMeshVertID. It must be rejected as corrupt and LOD 0 used.
    two = [part("prop", [box_mesh("props/two", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 1])])]
    path = add_fixture(fs, "corrupt_lod", two, version=44, corrupt_lod=1)
    m = models.load_model(fs, path, 20)
    total = validate_model(m, budget=20)
    check(m.lod == 0 and total < 192, "corrupt embedded LOD falls back to a valid LOD")

    # No usable geometry at all is a clean None, not a crash or partial mesh.
    check(models.load_model(fs, "models/test/missing.mdl", 20) is None, "missing model returns None")


def test_low_detail_root_lod():
    fs = MemoryFS()
    parts = [part("prop", [box_mesh("props/crate", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4, 2, 1])])]
    path = add_fixture(fs, "low_detail", parts, version=44)
    m = models.load_model(fs, path, 100, root_lod=2)
    validate_model(m)
    check(m.lod == 2 and m.tris == 12, "low detail starts from LOD 2 like Model Detail: Low")
    m = models.load_model(fs, path, 100, root_lod=1)
    validate_model(m)
    check(m.lod == 1 and m.tris == 48, "root_lod 1 starts from LOD 1")
    m = models.load_model(fs, path, 100, root_lod=9)
    validate_model(m)
    check(m.lod == 2 and m.tris == 12, "root_lod past the last LOD uses the coarsest LOD")
    m = models.load_model(fs, path, 6, root_lod=2)
    total = validate_model(m, budget=6)
    check(total < 12, "low detail still simplifies past its triangle budget")
    single = [part("prop", [box_mesh("props/single", (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5), 4, [4])])]
    path = add_fixture(fs, "low_single", single, version=44)
    m = models.load_model(fs, path, 60, root_lod=2)
    total = validate_model(m, budget=60)
    check(m.lod == 0 and total < 192, "low detail simplifies a single-LOD model to its budget")


def test_qem_optimal_placement_and_seams():
    def curved_mesh(n, bone_split=False):
        verts, grid = [], []
        for j in range(n + 1):
            row = []
            for i in range(n + 1):
                x = -50 + 100 * i / n
                y = -50 + 100 * j / n
                z = 12 * math.cos(x * 0.05) * math.cos(y * 0.05) + 4 * math.sin(x * 0.11)
                bone = 1 if bone_split and i < n // 2 else 0
                row.append(len(verts))
                verts.append((x, y, z, i / n, j / n, 0.0, 0.0, 1.0, bone))
            grid.append(row)
        tris = []
        for j in range(n):
            for i in range(n):
                a, b = grid[j][i], grid[j][i + 1]
                c, d = grid[j + 1][i], grid[j + 1][i + 1]
                tris += [(a, c, b), (b, c, d)]
        return {"material": "test/curved", "verts": verts, "lods": [tris]}

    fs = MemoryFS()
    curved = curved_mesh(12)
    path = add_fixture(fs, "curved_qem", [part("body", [curved])], version=44)
    orig = [v[:3] for v in curved["verts"]]
    m = models.load_model(fs, path, 160)
    total = validate_model(m, budget=160)
    moved = [v[5:8] for mesh in m.meshes for v in mesh.verts
             if min(sum((v[5 + k] - q[k]) ** 2 for k in range(3)) for q in orig) > 1e-6]
    check(moved, "QEM places collapsed vertices at the optimal point, not only at endpoints")
    check(total <= 160, "curved mesh decimates to its budget")

    # Rigid-skinning boundary: vertices on different bones stay apart while decimating.
    split = curved_mesh(12, bone_split=True)
    path = add_fixture(fs, "curved_bones", [part("body", [split])], version=44)
    m = models.load_model(fs, path, 160)
    validate_model(m, budget=160)
    mesh = m.meshes[0]
    check(set(mesh.bones) == {0, 1}, "both sides of the bone seam survive")
    cross = [math.dist(mesh.verts[a][5:], mesh.verts[b][5:])
             for tri in mesh.tris for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))
             if mesh.bones[a] != mesh.bones[b]]
    check(cross and min(cross) > 1.0, "QEM does not collapse edges across a bone seam")


def test_low_detail_viewmodel_and_vehicle():
    from bspconv import props, viewmodels

    check(viewmodels.LOW_DETAIL_MAX_TRIS >= 300, "low view models keep a useful triangle budget")
    check(viewmodels.LOW_DETAIL_ROOT_LOD == 1, "low view models start at LOD 1")
    check(props.LOW_VEHICLE_MAX_TRIS >= 300, "low vehicles keep a useful triangle budget")
    check(props.LOW_VEHICLE_ROOT_LOD == 1, "low vehicles start at LOD 1")
    check(props._is_vehicle("models/buggy.mdl", 0), "the Jeep uses the vehicle low path")
    check(props._is_vehicle("models/props_vehicles/car002a_physics.mdl", 0),
          "props_vehicles models use the vehicle low path")
    check(props._is_vehicle("props_vehicles/car002a_physics.mdl", 0),
          "relative props_vehicles paths use the vehicle low path")

    # A vehicle is many separate meshes (body and wheels). QEM must keep every part, instead of
    # welding touching parts together and collapsing a whole wheel away.
    boxes = [
        ("vehicle/body", (-1.0, -2.0, 0.5, 1.0, 2.0, 1.2)),
        ("vehicle/wheel_fl", (-1.1, -1.6, 0.0, -0.7, -1.0, 0.6)),
        ("vehicle/wheel_fr", (0.7, -1.6, 0.0, 1.1, -1.0, 0.6)),
        ("vehicle/wheel_rl", (-1.1, 1.0, 0.0, -0.7, 1.6, 0.6)),
        ("vehicle/wheel_rr", (0.7, 1.0, 0.0, 1.1, 1.6, 0.6)),
    ]
    fs = MemoryFS()
    meshes = [box_mesh(material, bounds, 4, [4]) for material, bounds in boxes]
    path = add_fixture(fs, "vehicle", [part("vehicle", meshes)], version=44)
    m = models.load_model(fs, path, 300, root_lod=viewmodels.LOW_DETAIL_ROOT_LOD)
    total = validate_model(m, budget=300)
    check(m.lod == 0 and total <= 300, "low vehicle decimates to its budget")
    check(len(m.meshes) == len(meshes), "every vehicle part survives low-detail decimation")
    for mesh, (_material, bounds) in zip(m.meshes, boxes):
        check(mesh.tris, "a vehicle part was collapsed away")
        center = [(bounds[k] + bounds[k + 3]) * 0.5 for k in range(3)]
        pts = [v[5:8] for v in mesh.verts]
        got = [sum(p[k] for p in pts) / len(pts) for k in range(3)]
        check(max(abs(got[k] - center[k]) for k in range(3)) < 0.75,
              "a vehicle part stayed in its own place")


def test_shared_viewmodel_budget():
    from bspconv import viewmodels

    check(viewmodels.LOW_DETAIL_MAX_TRIS == 744, "low view models use the larger separate role cap")
    check(viewmodels.viewmodel_budgets(744) == (384, 360),
          "low tier gives the weapon 384 and the arms 360 triangles")
    check(viewmodels.viewmodel_budgets(800) == (450, 350),
          "high tier gives the weapon 450 and the arms 350 triangles")
    check(viewmodels.viewmodel_weapon_budget(744) == 384, "weapon budget is separate from the arms")

    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table()
    w_bones, w_idx = arm_bone_table(include_fingers=False)
    weapon = add_fixture(fs, "vm_weapon_big", weapon_parts(w_idx["weapon_root"], n0=8),
                         version=44, bones=w_bones)
    arms = add_fixture(fs, "vm_arms", arms_parts(arm_bones, arm_idx), version=44, bones=arm_bones)
    w, a = viewmodels.load_viewmodel_parts(fs, weapon, arms, viewmodels.LOW_DETAIL_MAX_TRIS)
    check(w is not None and a is not None, "weapon and arms both load")
    check(w.tris <= viewmodels.LOW_WEAPON_TRIS, f"weapon {w.tris} exceeds its {viewmodels.LOW_WEAPON_TRIS}-triangle budget")
    check(a.tris <= viewmodels.LOW_ARMS_TRIS, f"arms {a.tris} exceed their 360-triangle budget")
    check(w.tris + a.tris <= viewmodels.LOW_DETAIL_MAX_TRIS, "both stay within the low-tier cap")
    validate_model(w, budget=viewmodels.LOW_WEAPON_TRIS)
    validate_model(a, budget=viewmodels.LOW_ARMS_TRIS)
    check(a.arms_lod == 0, "the finest LOD with fingers is used")
    prof = viewmodels.hand_profile(a, a.arm_rig)
    check(min(prof[0]["hand_tris"], prof[1]["hand_tris"]) >= viewmodels.HAND_MIN_TRIS,
          f"both hands keep their protected triangle floor: {prof}")
    check(prof[0]["finger_tris"] > 0 and prof[1]["finger_tris"] > 0,
          "both hands keep finger geometry")

    # A small weapon does not cap the arms: the roles have separate fixed budgets.
    small_weapon = add_fixture(fs, "vm_weapon_small",
                               weapon_parts(w_idx["weapon_root"], n0=2, resolutions=(2,)),
                               version=44, bones=w_bones)
    w2, a2 = viewmodels.load_viewmodel_parts(fs, small_weapon, arms, viewmodels.LOW_DETAIL_MAX_TRIS)
    check(w2 is not None and a2 is not None, "small weapon and big arms both load")
    check(a2.tris <= viewmodels.LOW_ARMS_TRIS, "arms stay within their own budget")
    check(a2.tris > 300, f"arms keep their own budget when the weapon is small: {a2.tris}")
    validate_model(w2, budget=viewmodels.LOW_WEAPON_TRIS)
    validate_model(a2, budget=viewmodels.LOW_ARMS_TRIS)


def test_creator_flag_and_toolgun_budget():
    from bspconv import props

    prop_list = props.read_prop_list(os.path.join(TOOLS, "props.txt"))
    creators = [(mdl, label) for mdl, label, _shape, flags in prop_list if flags & props.MODEL_CREATOR]
    check(creators and creators[0][0].endswith("cube1x1x1.mdl"), "props.txt maps a Creator prop")
    check(props.MODEL_CREATOR == 0x1000 and (props.MODEL_CREATOR & 0xFFF) == 0,
          "creator flag uses a free PPAK model flag bit")

    # A toolgun-like model: a large body plus a small, very dense spool. The spool has as many
    # triangles as the body, but it must get a small share of the 288-triangle weapon budget.
    def grid_patch(material, x0, y0, x1, y1, z, amp, n=12):
        verts, rows = [], []
        for j in range(n + 1):
            row = []
            for i in range(n + 1):
                row.append(len(verts))
                px, py = x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * j / n
                pz = z + amp * math.cos((px - x0) * 8.0) * math.cos((py - y0) * 8.0)
                verts.append((px, py, pz, i / n, j / n, 0.0, 0.0, 1.0, 0))
            rows.append(row)
        tris = []
        for j in range(n):
            for i in range(n):
                a, b = rows[j][i], rows[j][i + 1]
                c, d = rows[j + 1][i], rows[j + 1][i + 1]
                tris += [(a, c, b), (b, c, d)]
        return {"material": material, "verts": verts, "lods": [tris]}

    fs = MemoryFS()
    meshes = [
        grid_patch("toolgun/body", -0.5, -0.125, 0.5, 0.125, 0.0, 0.012),
        grid_patch("toolgun/spool", 0.05, 0.05, 0.15, 0.15, 0.3, 0.003),
    ]
    path = add_fixture(fs, "toolgun", [part("toolgun", meshes)], version=44)
    budget = 288
    m = models.load_model(fs, path, budget, root_lod=1)
    total = validate_model(m, budget=budget)
    tris = {mesh.material: len(mesh.tris) for mesh in m.meshes}
    check(tris.get("toolgun/body", 0) >= 200, f"toolgun body starved: {tris}")
    check(tris.get("toolgun/spool", 999) <= 60, f"toolgun spool took too many triangles: {tris}")
    check(total <= budget and total > 0, "toolgun stays within its budget")


def main():
    tests = [
        test_weapon_viewmodel,
        test_shared_viewmodel_budget,
        test_creator_flag_and_toolgun_budget,
        test_hl2_prop_embedded_lods,
        test_portal2_prop_v49,
        test_ragdoll_fixups,
        test_lod_fallbacks,
        test_low_detail_root_lod,
        test_qem_optimal_placement_and_seams,
        test_low_detail_viewmodel_and_vehicle,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} model tests passed")


if __name__ == "__main__":
    main()
