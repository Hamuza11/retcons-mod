"""Dedicated first-person arms and hand path.

The arms model is loaded from the finest authored LOD that still has geometry on both hands
(and fingers when the skeleton has a finger rig). Its triangle budget is separate from the
weapon body, and hand geometry has a protected minimum triangle floor during simplification.
Arm bones merge onto the weapon skeleton strictly: any missing used bone is an error.
"""

import math

from ..animation import AnimDesc, Skeleton, mat_mul, quat_matrix
from ..models import ModelMesh, StudioModel, _qem_decimate, load_model, load_model_lods
from ..source.studio import read_mdl
from .bones import (ViewmodelError, check_both_hands, hand_profile, hand_rig, merge_bone_map,
                    validate_hand_rig)

IDLE_ACTS = ("ACT_VM_IDLE", "ACT_VM_IDLE_LOWERED", "ACT_VM_DRAW")

HIGH_WEAPON_TRIS = 450
HIGH_ARMS_TRIS = 350
HIGH_DETAIL_MAX_TRIS = HIGH_WEAPON_TRIS + HIGH_ARMS_TRIS
LOW_WEAPON_TRIS = 384
LOW_ARMS_TRIS = 360
LOW_DETAIL_MAX_TRIS = LOW_WEAPON_TRIS + LOW_ARMS_TRIS
LOW_DETAIL_ROOT_LOD = 1
HAND_MIN_TRIS = 96  # protected floor for each hand, measured from the finger-posable meshes
FINGER_MIN_TRIS = 15  # part of the hand floor kept on finger bones (about 3 per finger)


def viewmodel_budgets(total=None):
    """(weapon, arms) triangle budgets. The roles have separate fixed budgets, not one shared split."""
    if total is None:
        return LOW_WEAPON_TRIS, LOW_ARMS_TRIS
    if total >= HIGH_DETAIL_MAX_TRIS:
        return HIGH_WEAPON_TRIS, HIGH_ARMS_TRIS
    if total >= LOW_DETAIL_MAX_TRIS:
        return LOW_WEAPON_TRIS, LOW_ARMS_TRIS
    if total <= 0:
        return 0, 0
    weapon = min(LOW_WEAPON_TRIS, total * LOW_WEAPON_TRIS // LOW_DETAIL_MAX_TRIS)
    return weapon, total - weapon


def viewmodel_weapon_budget(max_tris):
    return viewmodel_budgets(max_tris)[0]


def viewmodel_arms_budget(max_tris):
    return viewmodel_budgets(max_tris)[1]


def _idle(sk):
    for act in IDLE_ACTS:
        for fi, f in enumerate(sk.files):
            for label, a, anim, _flags in f.sequences():
                if a == act and 0 <= anim < f.num_anims:
                    return fi, AnimDesc(f, anim)
    for fi, f in enumerate(sk.files):
        for label, a, anim, _flags in f.sequences():
            if "idle" in label.lower() and 0 <= anim < f.num_anims:
                return fi, AnimDesc(f, anim)
    return None


def _world_matrices(sk, pose):
    world = []
    for bi, bone in enumerate(sk.bones):
        pos, quat = pose[bi]
        local = quat_matrix(quat, pos)
        world.append(mat_mul(world[bone.parent], local) if bone.parent >= 0 else local)
    return world


def _apply(mat, v):
    n = [sum(mat[r][k] * v[2 + k] for k in range(3)) for r in range(3)]
    ln = math.sqrt(sum(c * c for c in n)) or 1.0
    p = [sum(mat[r][k] * v[5 + k] for k in range(3)) + mat[r][3] for r in range(3)]
    return (v[0], v[1], n[0] / ln, n[1] / ln, n[2] / ln, p[0], p[1], p[2])


def _used_bones(model):
    return {b for mesh in model.meshes for b in mesh.bones}


def _refresh_bounds(m):
    pts = [v[5:8] for mesh in m.meshes for v in mesh.verts]
    if pts:
        m.mins = tuple(min(p[k] for p in pts) for k in range(3))
        m.maxs = tuple(max(p[k] for p in pts) for k in range(3))
    m.tris = sum(len(mesh.tris) for mesh in m.meshes)


def load_arms_model(fs, arms_path, max_tris=None, skin=0):
    """Loads arms from the finest valid LOD with both hands (and fingers when the rig has them),
    then simplifies to max_tris with a protected triangle floor for each hand."""
    data = fs.read(arms_path)
    if data is None:
        return None
    mdl = read_mdl(data, arms_path)
    rig = validate_hand_rig(hand_rig(mdl.bones), arms_path)
    lods = load_model_lods(fs, arms_path, skin=skin)
    if not lods:
        raise ViewmodelError(f"{arms_path}: no valid LOD")
    require_fingers = rig["has_fingers"]
    chosen = None
    chosen_prof = None
    for lod in sorted(lods):
        model = lods[lod]
        prof = hand_profile(model, rig)
        hands_ok = prof[0]["hand_tris"] > 0 and prof[1]["hand_tris"] > 0
        if not hands_ok:
            continue
        if require_fingers:
            if not (prof[0]["finger_tris"] > 0 and prof[1]["finger_tris"] > 0):
                continue
        chosen, chosen_prof = lod, prof
        break
    if chosen is None:
        what = "finger geometry on both hands" if require_fingers else "both hands"
        raise ViewmodelError(f"{arms_path}: no valid LOD has {what}")
    arms = lods[chosen]
    arms.arm_rig = rig
    arms.arm_bones = mdl.bones
    arms.arms_lod = chosen
    arms.hand_profile = chosen_prof
    if max_tris is not None and arms.tris > max_tris:
        if max_tris <= 0:
            raise ViewmodelError(f"{arms_path}: arms triangle budget is {max_tris}")
        floor = min(HAND_MIN_TRIS, max_tris // 2)
        protected = []
        for side in rig["sides"]:
            # The hand floor covers the whole hand (hand and fingers). The finger floor is a
            # subset of it: enough triangles stay on finger bones so the posed model still
            # has fingers after simplification. The full hand set comes first, so strict
            # part budgets still spend the floor once.
            hand_set = set(side["bone_set"])
            fingers = set(side["finger_bones"])
            if hand_set:
                protected.append((hand_set, floor))
            if fingers and floor > 0:
                protected.append((fingers, min(FINGER_MIN_TRIS, max(1, floor // 2))))
        _qem_decimate(arms, max_tris, protected_groups=protected)
        arms.meshes = [mesh for mesh in arms.meshes if mesh.tris]
        _refresh_bounds(arms)
        if arms.tris > max_tris:
            raise ViewmodelError(
                f"{arms_path}: arms simplification stopped at {arms.tris} triangles (budget {max_tris})")
        after = hand_profile(arms, rig)
        for i, (side, before) in enumerate(zip(rig["sides"], chosen_prof)):
            want = min(before["hand_tris"], floor)
            if after[i]["hand_tris"] < want:
                raise ViewmodelError(
                    f"{arms_path}: {side['label']} hand fell to {after[i]['hand_tris']} triangles, "
                    f"below its protected floor {want}")
        arms.hand_profile = after
    return arms


def merge_arms(weapon_bones, arms, arms_path="<arms>"):
    """Builds and attaches the strict arm bone map for an arms model."""
    rig = getattr(arms, "arm_rig", None)
    arm_bones = getattr(arms, "arm_bones", None)
    if rig is None or arm_bones is None:
        raise ViewmodelError(f"{arms_path}: arms model has no rig data")
    arms.bone_map = merge_bone_map(weapon_bones, arm_bones, _used_bones(arms), rig, arms_path)
    return arms.bone_map


def load_viewmodel_parts(fs, mdl_path, arms_path, max_tris=None, skin=0, root_lod=0,
                         weapon_tris=None, arms_tris=None):
    """Loads the weapon and its arms with separate role budgets and a strict arm bone map.
    Close-up LOD preference keeps the weapon body at its most detailed usable LOD instead of
    dropping to a tiny far-distance LOD that leaves parts out."""
    w_budget, a_budget = viewmodel_budgets(max_tris)
    if weapon_tris is not None:
        w_budget = weapon_tris
    if arms_tris is not None:
        a_budget = arms_tris
    weapon = load_model(fs, mdl_path, w_budget, skin, root_lod=root_lod, strict=True, prefer_detail=True)
    if weapon is None:
        return None, None
    if not arms_path or a_budget <= 0:
        return weapon, None
    arms = load_arms_model(fs, arms_path, a_budget)
    if arms is None:
        return weapon, None
    data = fs.read(mdl_path)
    weapon_mdl = read_mdl(data, mdl_path)
    merge_arms(weapon_mdl.bones, arms, arms_path)
    return weapon, arms


def _pose_weapon_into(out, weapon, skin_m):
    for mesh in weapon.meshes:
        nm = ModelMesh(mesh.material)
        nm.tris = list(mesh.tris)
        nm.verts = [_apply(skin_m[b] if b < len(skin_m) else skin_m[0], v)
                    for v, b in zip(mesh.verts, mesh.bones)]
        nm.bones = list(mesh.bones)
        nm.src = list(mesh.src)
        nm.mdl_ofs = mesh.mdl_ofs
        nm.key = mesh.key
        out.meshes.append(nm)


def _pose_arms_into(out, arms, world, arms_path, require_hands=True):
    """Poses every arm vertex with the strict bone map. No vertex or triangle is dropped."""
    bone_map = getattr(arms, "bone_map", None)
    rig = getattr(arms, "arm_rig", None)
    arm_bones = getattr(arms, "arm_bones", None)
    if bone_map is None or rig is None or arm_bones is None:
        raise ViewmodelError(f"{arms_path}: arms model is not merged")
    amats = []
    for ab, target in enumerate(bone_map):
        if target < 0:
            amats.append(None)
        else:
            amats.append(mat_mul(world[target], arm_bones[ab].pose_to_bone))
    for mesh in arms.meshes:
        nm = ModelMesh(mesh.material)
        nm.is_arms = True
        for v, ab in zip(mesh.verts, mesh.bones):
            if ab >= len(amats) or amats[ab] is None:
                raise ViewmodelError(
                    f"{arms_path}: vertex uses arm bone {ab} with no weapon bone match (unposed vertex)")
            nm.verts.append(_apply(amats[ab], v))
            nm.bones.append(ab)
        nm.src = list(mesh.src)
        nm.tris = list(mesh.tris)
        nm.mdl_ofs = mesh.mdl_ofs
        nm.key = mesh.key
        out.meshes.append(nm)
    check_both_hands(arms, rig, arms_path, require_hands)


def load_viewmodel(fs, mdl_path, arms_path, max_tris=None, skin=0, arms_tris=None, root_lod=0):
    """The weapon (and arms, if given) posed at its idle frame. None if the weapon can't be read."""
    if arms_tris is None:
        weapon, arms = load_viewmodel_parts(fs, mdl_path, arms_path, max_tris, skin, root_lod)
    else:
        weapon, arms = load_viewmodel_parts(fs, mdl_path, arms_path, max_tris, skin, root_lod,
                                            weapon_tris=max_tris, arms_tris=arms_tris)
    if weapon is None:
        return None
    if arms_path and arms is None:
        raise ViewmodelError(f"{arms_path}: arms model is not readable or has no valid hand LOD")
    sk = Skeleton(fs, mdl_path)
    found = _idle(sk)
    pose = sk.local_pose(found[0], found[1], 0.0) if found else [(b.pos, b.quat) for b in sk.bones]
    world = _world_matrices(sk, pose)
    skin_m = [mat_mul(world[b], sk.bones[b].pose_to_bone) for b in range(len(sk.bones))]
    out = StudioModel(mdl_path)
    out.lod, out.surfaceprop, out.mass = weapon.lod, weapon.surfaceprop, 1.0
    _pose_weapon_into(out, weapon, skin_m)
    if arms is not None:
        if len(sk.bones) != len(read_mdl(fs.read(mdl_path), mdl_path).bones):
            raise ViewmodelError(f"{mdl_path}: animation skeleton and model bone counts differ")
        _pose_arms_into(out, arms, world, arms_path, getattr(arms, "arm_rig")["has_fingers"])
        out.arms_lod = getattr(arms, "arms_lod", None)
    _refresh_bounds(out)
    return out


def load_arms_only(fs, anim_path, arms_path, max_tris=None):
    """Just the arms, posed by an animation-only model (GMod's c_arms.mdl and its fists idle)."""
    sk = Skeleton(fs, anim_path)
    found = _idle(sk)
    if not found:
        return None
    arms = load_arms_model(fs, arms_path, max_tris)
    if arms is None:
        return None
    merge_arms(sk.bones, arms, arms_path)
    pose = sk.local_pose(found[0], found[1], 0.0)
    world = _world_matrices(sk, pose)
    out = StudioModel(arms_path)
    out.lod, out.surfaceprop, out.mass = arms.lod, "flesh", 1.0
    _pose_arms_into(out, arms, world, arms_path, getattr(arms, "arm_rig")["has_fingers"])
    _refresh_bounds(out)
    return out
