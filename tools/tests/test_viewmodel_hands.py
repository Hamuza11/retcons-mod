#!/usr/bin/env python3
"""Tests for the dedicated first-person hand path: fingered LOD choice, hand floor,
strict bone merge, bind checks and palette-safe posing."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from bspconv import models, viewmodels, vmbuild  # noqa: E402
from bspconv.viewmodel.bones import ViewmodelError  # noqa: E402
from studio_fixtures import (  # noqa: E402
    MemoryFS,
    add_fixture,
    arm_bone_table,
    arms_parts,
    check,
    flat_bones,
    validate_model,
    weapon_parts,
    box_mesh,
    part,
)


def expect_view_error(fn, label, text=None):
    try:
        fn()
    except ViewmodelError as exc:
        if text is not None:
            check(text.lower() in str(exc).lower(), f"{label}: unexpected message: {exc}")
        return exc
    raise AssertionError(f"{label}: expected ViewmodelError")


def arm_fixture(fs, name, bones=None, index=None, **kw):
    if bones is None:
        bones, index = arm_bone_table()
    return add_fixture(fs, name, arms_parts(bones, index, **kw), version=44, bones=bones)


def smooth_arm_fixture(fs, name, n0=6, resolutions=(6, 2)):
    """Arms with smooth skin weights across forearm, upper arm, hand and finger bones.

    The rigid dominant-bone conversion turns this into many small bone parts, like a real
    Source first-person arm mesh.
    """
    bones, index = arm_bone_table()
    meshes = []
    for side in "lr":
        x0 = -0.75 if side == "l" else 0.15
        names = ["forearm", "upperarm", "hand"] + [f"finger{f}" for f in range(5)]
        side_bones = [index[f"valvebiped.bip01_{side}_{n}"] for n in names]
        base = box_mesh("arms/skin", (x0, -0.8, 0.0, x0 + 0.5, 0.6, 0.2), n0, list(resolutions),
                        bone=0)
        verts = []
        for v in base["verts"]:
            x, y, z, u, vv, nx, ny, nz, _bone = v
            if y > 0.25:
                dom = side_bones[3 + min(4, int((y - 0.25) / 0.07))]
            elif y > -0.3:
                dom = side_bones[2]
            elif y > -0.55:
                dom = side_bones[0]
            else:
                dom = side_bones[1]
            k = side_bones.index(dom)
            other = side_bones[(k + (1 if x > x0 + 0.25 else -1)) % len(side_bones)]
            verts.append((x, y, z, u, vv, nx, ny, nz, ((dom, 0.7), (other, 0.3))))
        meshes.append({"material": "arms/skin", "verts": verts, "lods": base["lods"]})
    return add_fixture(fs, name, [part("arms", meshes)], version=44, bones=bones)


def weapon_fixture(fs, name, bones, index, n0=8, resolutions=(8,)):
    return add_fixture(fs, name, weapon_parts(index["weapon_root"], n0=n0, resolutions=resolutions),
                       version=44, bones=bones)


def test_finest_fingered_lod_and_hand_floor():
    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table()
    arms_path = arm_fixture(fs, "arms", arm_bones, arm_idx)
    arms = viewmodels.load_arms_model(fs, arms_path, max_tris=220)
    check(arms is not None, "arms load")
    check(arms.arms_lod == 0, "LOD 0 (the finest LOD with fingers) is chosen, not LOD 1")
    check(arms.tris <= 220, f"arms simplified to {arms.tris} triangles, budget 220")
    check(arms.tris > 0, "arms have geometry")
    prof = viewmodels.hand_profile(arms, arms.arm_rig)
    check(prof[0]["hand_tris"] >= viewmodels.HAND_MIN_TRIS,
          f"left hand {prof[0]['hand_tris']} below floor {viewmodels.HAND_MIN_TRIS}")
    check(prof[1]["hand_tris"] >= viewmodels.HAND_MIN_TRIS,
          f"right hand {prof[1]['hand_tris']} below floor {viewmodels.HAND_MIN_TRIS}")
    check(prof[0]["finger_tris"] > 0 and prof[1]["finger_tris"] > 0,
          "both hands keep finger triangles after simplification")
    validate_model(arms, budget=220)


def test_role_budgets_and_merge_map():
    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table()
    arms_path = arm_fixture(fs, "arms", arm_bones, arm_idx)
    w_bones, w_idx = arm_bone_table(include_fingers=False)
    weapon_path = weapon_fixture(fs, "weapon", w_bones, w_idx)
    w, a = viewmodels.load_viewmodel_parts(fs, weapon_path, arms_path, viewmodels.LOW_DETAIL_MAX_TRIS)
    check(w is not None and a is not None, "weapon and arms load")
    check(w.tris <= viewmodels.LOW_WEAPON_TRIS and a.tris <= viewmodels.LOW_ARMS_TRIS,
          f"separate role budgets: w={w.tris} a={a.tris}")
    check(w.tris + a.tris <= viewmodels.LOW_DETAIL_MAX_TRIS, "low tier cap")
    used = {b for mesh in a.meshes for b in mesh.bones}
    check(all(a.bone_map[b] >= 0 for b in used), "every used arm vertex bone has a weapon match")
    # The weapon skeleton has no finger names, so finger bones inherit the matched hand ancestor.
    for side in ("l", "r"):
        fb = arm_idx[f"valvebiped.bip01_{side}_finger0"]
        check(a.bone_map[fb] == w_idx[f"valvebiped.bip01_{side}_hand"],
              "finger bone follows its matched hand ancestor")
    # When the weapon skeleton has finger bones, the finger bone maps to its own name.
    w_bones2, w_idx2 = arm_bone_table(include_fingers=True)
    weapon2 = weapon_fixture(fs, "weapon_fingers", w_bones2, w_idx2, n0=2, resolutions=(2,))
    w2, a2 = viewmodels.load_viewmodel_parts(fs, weapon2, arms_path, viewmodels.LOW_DETAIL_MAX_TRIS)
    check(a2 is not None, "arms load with full finger skeleton")
    for side in ("l", "r"):
        fb = arm_idx[f"valvebiped.bip01_{side}_finger0"]
        check(a2.bone_map[fb] == w_idx2[f"valvebiped.bip01_{side}_finger0"],
              "finger bone maps to its own weapon finger bone")


def test_twist_bones_follow_forearm():
    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table(include_twist=True)
    twist = ("valvebiped.bip01_l_ulna", "valvebiped.bip01_l_wrist")
    arms_path = arm_fixture(fs, "arms_twist", arm_bones, arm_idx, extra_bones=twist)
    w_bones, w_idx = arm_bone_table(include_fingers=False)
    weapon_path = weapon_fixture(fs, "weapon", w_bones, w_idx)
    _w, arms = viewmodels.load_viewmodel_parts(fs, weapon_path, arms_path,
                                                weapon_tris=10000, arms_tris=10000)
    check(arms is not None, "arms with twist bones load")
    used = {b for mesh in arms.meshes for b in mesh.bones}
    forearm = w_idx["valvebiped.bip01_l_forearm"]
    for name in twist:
        ab = arm_idx[name]
        check(ab in used, f"{name} geometry is present")
        check(arms.bone_map[ab] == forearm,
              f"{name} follows the matched forearm when the weapon skeleton lacks it")
    check(all(arms.bone_map[b] >= 0 for b in used), "every used arm bone has a weapon match")


def test_pose_and_no_unposed_vertices():
    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table()
    arms_path = arm_fixture(fs, "arms", arm_bones, arm_idx)
    w_bones, w_idx = arm_bone_table(include_fingers=False)
    weapon_path = weapon_fixture(fs, "weapon", w_bones, w_idx)
    vm = viewmodels.load_viewmodel(fs, weapon_path, arms_path, viewmodels.LOW_DETAIL_MAX_TRIS)
    check(vm is not None, "posed view model loads")
    validate_model(vm, budget=viewmodels.LOW_DETAIL_MAX_TRIS)
    arm_meshes = [m for m in vm.meshes if getattr(m, "is_arms", False)]
    check(arm_meshes, "posed view model has arm meshes")
    check(vm.tris == sum(len(m.tris) for m in vm.meshes), "triangle total")
    # No arm vertex or triangle was dropped, and every output vertex is posed (finite, in bounds).
    _w, arms = viewmodels.load_viewmodel_parts(fs, weapon_path, arms_path, viewmodels.LOW_DETAIL_MAX_TRIS)
    check(sum(len(m.verts) for m in arm_meshes) == sum(len(m.verts) for m in arms.meshes),
          "all arm vertices are kept and posed")
    check(sum(len(m.tris) for m in arm_meshes) == sum(len(m.tris) for m in arms.meshes),
          "all arm triangles are kept")
    check(vm.tris == _w.tris + arms.tris, "posed view model uses both budgets")
    check(vm.surfaceprop == _w.surfaceprop, "weapon surface property is kept")


def test_missing_hand_or_bone_is_an_error():
    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table()
    # Weapon skeleton has no left hand bone: a used hand bone must exact-match.
    names = [b["name"] for b in arm_bones if not (b["name"].endswith("_l_hand") or "_l_finger" in b["name"])]
    bad_w_bones = flat_bones(names)
    bad_w_idx = {b["name"]: i for i, b in enumerate(bad_w_bones)}
    arms_path = arm_fixture(fs, "arms", arm_bones, arm_idx)
    weapon_bad = weapon_fixture(fs, "weapon_no_lhand", bad_w_bones, bad_w_idx, n0=2, resolutions=(2,))
    expect_view_error(lambda: viewmodels.load_viewmodel_parts(fs, weapon_bad, arms_path, viewmodels.LOW_DETAIL_MAX_TRIS),
                      "missing left hand match", "left")

    # A used non-finger arm bone (forearm) needs an exact name match.
    arms_sleeve = arm_fixture(fs, "arms_sleeve", arm_bones, arm_idx,
                              extra_bone="valvebiped.bip01_l_forearm")
    w_bones, w_idx = arm_bone_table(include_fingers=False)
    keep = [b["name"] for b in w_bones if "forearm" not in b["name"]]
    flat_w = flat_bones(keep)
    flat_idx = {b["name"]: i for i, b in enumerate(flat_w)}
    weapon_flat = weapon_fixture(fs, "weapon_no_forearm", flat_w, flat_idx, n0=2, resolutions=(2,))
    expect_view_error(lambda: viewmodels.load_viewmodel_parts(fs, weapon_flat, arms_sleeve, viewmodels.LOW_DETAIL_MAX_TRIS),
                      "missing forearm match", "forearm")

    # Arms skeleton lacks a hand bone.
    r_bones, r_idx = arm_bone_table(sides=("r",))
    arms_r = arm_fixture(fs, "arms_only_r", r_bones, r_idx, sides="r", hands="r")
    expect_view_error(lambda: viewmodels.load_arms_model(fs, arms_r, 360),
                      "missing skeleton hand", "LEFT hand")

    # Skeleton has both hands but the mesh has only the left hand.
    both_bones, both_idx = arm_bone_table()
    arms_one = arm_fixture(fs, "arms_one_hand", both_bones, both_idx, hands="l")
    expect_view_error(lambda: viewmodels.load_arms_model(fs, arms_one, 360),
                      "missing right hand geometry", "hand")

    # Skeleton has fingers but no LOD has finger geometry.
    no_finger_parts = arms_parts(both_bones, both_idx, include_fingers=False)
    arms_no_fingers = add_fixture(fs, "arms_fingers_missing_geo", no_finger_parts, version=44,
                                  bones=both_bones)
    expect_view_error(lambda: viewmodels.load_arms_model(fs, arms_no_fingers, 360),
                      "finger rig without finger geometry", "finger")

    # Without a finger rig, hand-only geometry is accepted and the finest hand LOD is used.
    h_bones, h_idx = arm_bone_table(include_fingers=False)
    hand_only = arm_fixture(fs, "arms_no_finger_rig", h_bones, h_idx, include_fingers=False)
    arms = viewmodels.load_arms_model(fs, hand_only, 360)
    check(arms is not None and not arms.arm_rig["has_fingers"], "hand-only rig is detected")
    check(arms.arms_lod == 0, "finest hand LOD is chosen")


def test_invalid_bind_matrix_is_rejected():
    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table()
    w_bones, w_idx = arm_bone_table(include_fingers=False)
    weapon = weapon_fixture(fs, "weapon", w_bones, w_idx, n0=2, resolutions=(2,))
    bad_arm_bones = [dict(b) for b in arm_bones]
    bad_arm_bones[arm_idx["valvebiped.bip01_l_hand"]]["pose_to_bone"] = [
        2.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    arms_bad = arm_fixture(fs, "arms_bad_bind", bad_arm_bones, arm_idx)
    expect_view_error(lambda: viewmodels.load_viewmodel_parts(fs, weapon, arms_bad, viewmodels.LOW_DETAIL_MAX_TRIS),
                      "bad arm bind matrix", "orthonormal")
    good_arms = arm_fixture(fs, "arms", arm_bones, arm_idx)
    bad_w_bones = [dict(b) for b in w_bones]
    bad_w_bones[0]["pose_to_bone"] = [
        1.0, 0.0, 0.0, 0.0, 0.0, 2.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    weapon_bad = weapon_fixture(fs, "weapon_bad_bind", bad_w_bones, w_idx, n0=2, resolutions=(2,))
    expect_view_error(lambda: viewmodels.load_viewmodel_parts(fs, weapon_bad, good_arms, viewmodels.LOW_DETAIL_MAX_TRIS),
                      "bad weapon bind matrix", "orthonormal")


def test_smooth_skin_arms_reach_budget():
    fs = MemoryFS()
    path = smooth_arm_fixture(fs, "arms_smooth")
    for budget in (360, 220):
        arms = viewmodels.load_arms_model(fs, path, max_tris=budget)
        check(arms is not None and arms.tris <= budget,
              f"smooth-skin arms reach budget {budget}: {arms.tris}")
        check(arms.arms_lod == 0, "the finest fingered LOD is used")
        prof = viewmodels.hand_profile(arms, arms.arm_rig)
        for label, info in zip(("left", "right"), prof):
            check(info["hand_tris"] >= viewmodels.HAND_MIN_TRIS,
                  f"{label} hand keeps its floor at budget {budget}: {info['hand_tris']}")
            check(info["finger_tris"] > 0, f"{label} fingers survive at budget {budget}")
        validate_model(arms, budget=budget)


def test_weapon_keeps_parts_instead_of_tiny_far_lod():
    fs = MemoryFS()
    meshes = [box_mesh("weapon/physcannon", (0.0, -0.12, 0.0, 0.9, 0.12, 0.25), 8, [8, 4, 1], bone=0),
              # The gauge mesh exists only in the two detailed LODs, like a small part removed at LOD 2.
              box_mesh("weapon/gauge", (0.25, -0.05, 0.25, 0.45, 0.05, 0.4), 4, [4, 2], bone=1)]
    for k in range(4):
        y = -0.14 + 0.12 * k
        meshes.append(box_mesh("weapon/physcannon", (0.9, y - 0.02, 0.04 + 0.03 * k,
                                                    1.25, y + 0.02, 0.10 + 0.03 * k),
                               4, [4, 2, 1], bone=2 + k))
    path = add_fixture(fs, "physcannon_lods", [part("weapon", meshes)], version=44)

    # Plain model loading still accepts a far-distance LOD that fits the budget.
    plain = models.load_model(fs, path, 384, root_lod=1, strict=True)
    check(plain is not None and plain.lod == 2 and plain.tris == 60,
          f"plain loading picks the small authored LOD: lod={getattr(plain, 'lod', None)} tris={getattr(plain, 'tris', None)}")
    check("weapon/gauge" not in {mesh.material for mesh in plain.meshes},
          "the far authored LOD has no gauge mesh")

    for budget in (viewmodels.LOW_WEAPON_TRIS, 300):
        w, _arms = viewmodels.load_viewmodel_parts(fs, path, "", viewmodels.LOW_DETAIL_MAX_TRIS,
                                                  root_lod=viewmodels.LOW_DETAIL_ROOT_LOD,
                                                  weapon_tris=budget, arms_tris=viewmodels.LOW_ARMS_TRIS)
        check(w is not None and w.lod == 1, f"weapon uses the detailed LOD and simplifies: lod={getattr(w, 'lod', None)}")
        check(w.tris <= budget, f"weapon fits budget {budget}: {w.tris}")
        check("weapon/gauge" in {mesh.material for mesh in w.meshes},
              "the gauge part survives simplification from the detailed LOD")
        validate_model(w, budget=budget)

    # An authored LOD that fills the budget is kept whole.
    kept = models.load_model(fs, path, 450, root_lod=1, strict=True, prefer_detail=True)
    check(kept is not None and kept.lod == 1 and kept.tris == 432,
          "a fitting authored LOD near the budget is not simplified")

    # When root_lod skips LOD 0 and every allowed LOD is far below the budget, the view-model
    # path still uses the finer LOD and simplifies it to the budget.
    fine = [box_mesh("weapon/physcannon", (0.0, -0.12, 0.0, 0.9, 0.12, 0.25), 8, [8, 2, 1], bone=0),
            box_mesh("weapon/gauge", (0.25, -0.05, 0.25, 0.45, 0.05, 0.4), 4, [4, 1], bone=1)]
    for k in range(4):
        y = -0.14 + 0.12 * k
        fine.append(box_mesh("weapon/physcannon", (0.9, y - 0.02, 0.04 + 0.03 * k,
                                                    1.25, y + 0.02, 0.10 + 0.03 * k),
                             4, [4, 1], bone=2 + k))
    fine_path = add_fixture(fs, "physcannon_lods_fine", [part("weapon", fine)], version=44)
    plain_fine = models.load_model(fs, fine_path, 384, root_lod=1, strict=True)
    check(plain_fine is not None and plain_fine.lod == 1 and plain_fine.tris == 108,
          "plain loading starts at root_lod 1")
    w_fine, _arms = viewmodels.load_viewmodel_parts(
        fs, fine_path, "", viewmodels.LOW_DETAIL_MAX_TRIS, root_lod=viewmodels.LOW_DETAIL_ROOT_LOD,
        weapon_tris=viewmodels.LOW_WEAPON_TRIS, arms_tris=viewmodels.LOW_ARMS_TRIS)
    check(w_fine is not None and w_fine.lod == 0 and w_fine.tris <= viewmodels.LOW_WEAPON_TRIS,
          f"view-model weapon uses the finer LOD: lod={getattr(w_fine, 'lod', None)} tris={getattr(w_fine, 'tris', None)}")
    check("weapon/gauge" in {mesh.material for mesh in w_fine.meshes},
          "the gauge part survives from the finer LOD")
    validate_model(w_fine, budget=viewmodels.LOW_WEAPON_TRIS)


def test_texture_roles():
    for name in ("low", "high"):
        tier = vmbuild.TIERS[name]
        check(tier["skin_tex"] > tier["tex"], f"{name} skin texture is larger than the weapon texture")
        check(tier["max_tris"] == tier["weapon_tris"] + tier["arms_tris"],
              f"{name} cap is the sum of its separate role budgets")
    check(vmbuild.TIERS["low"]["weapon_tris"] == viewmodels.LOW_WEAPON_TRIS == 384,
          "low weapon budget")
    check(vmbuild.TIERS["low"]["arms_tris"] == viewmodels.LOW_ARMS_TRIS == 360,
          "low arms budget")
    check(vmbuild.TIERS["low"]["max_tris"] == viewmodels.LOW_DETAIL_MAX_TRIS == 744,
          "low cap raised above the old 480 shared cap")
    check(vmbuild.TIERS["high"]["weapon_tris"] == 450 and vmbuild.TIERS["high"]["arms_tris"] == 350,
          "high role budgets")


def main():
    tests = [
        test_finest_fingered_lod_and_hand_floor,
        test_role_budgets_and_merge_map,
        test_twist_bones_follow_forearm,
        test_pose_and_no_unposed_vertices,
        test_missing_hand_or_bone_is_an_error,
        test_invalid_bind_matrix_is_rejected,
        test_smooth_skin_arms_reach_budget,
        test_weapon_keeps_parts_instead_of_tiny_far_lod,
        test_texture_roles,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} view-model hand tests passed")


if __name__ == "__main__":
    main()
