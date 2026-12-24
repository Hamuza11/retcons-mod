"""Hand rig detection and the strict arm-to-weapon bone map for first-person models."""

import math

FINGER_COUNT = 5
SEGMENTS = 3
_HL2 = [[("valvebiped.bip01_%s_finger%d%s" % ("{s}", f, k)) for k in ("", "1", "2")]
        for f in range(FINGER_COUNT)]
_TF2_NAMES = ("thumb", "index", "middle", "ring", "pinky")
_HELPER_BONES = frozenset(("ulna", "wrist"))


class ViewmodelError(ValueError):
    """A first-person model cannot be merged or posed without dropping or distorting geometry."""


def _names(bones):
    return {b.name.lower(): i for i, b in enumerate(bones)}


def _is_helper_bone(name):
    """True for ValveBiped arm twist bones, which deform but are not core joints."""
    return any(part in _HELPER_BONES for part in name.split("_"))


def hand_rig(bones):
    """Detects both hand bones and their finger chains in an arms skeleton.

    Returns {"sides": [...], "has_fingers": bool}. Each side has its hand bone index (-1 if
    absent), finger bone chains and the bone index sets used for geometry checks and protection.
    """
    names = _names(bones)
    sides = []
    for s, side in enumerate(("l", "r")):
        hl2 = [[name.format(s=side) for name in chain] for chain in _HL2]
        tf2 = [[f"bip_{n}_{k}_{side}" for k in range(SEGMENTS)] for n in _TF2_NAMES]
        chains = max((hl2, tf2), key=lambda c: sum(1 for f in c for n in f if n in names))
        hand = next((names[n] for n in (f"valvebiped.bip01_{side}_hand", f"bip_hand_{side}")
                     if n in names), -1)
        fingers = tuple(tuple(names.get(n, -1) for n in chain) for chain in chains)
        finger_bones = {b for chain in fingers for b in chain if b >= 0}
        any_finger_name = any(chain[0] >= 0 for chain in fingers)
        finger_chains = sum(1 for chain in fingers if chain[0] >= 0)
        complete = any_finger_name and finger_chains >= 3
        bone_set = ({hand} if hand >= 0 else set()) | finger_bones if complete else ({hand} if hand >= 0 else set())
        sides.append({
            "side": side,
            "label": "LEFT" if side == "l" else "RIGHT",
            "hand": hand,
            "fingers": fingers,
            "finger_bones": finger_bones if complete else set(),
            "bone_set": bone_set,
            "any_finger_name": any_finger_name,
            "complete_fingers": complete,
        })
    has_l = sides[0]["any_finger_name"] or sides[1]["any_finger_name"]
    if not has_l:
        return {"sides": sides, "has_fingers": False}
    return {"sides": sides, "has_fingers": True}


def validate_hand_rig(rig, path):
    """Checks that the arms skeleton has both hands and a complete finger rig (or none at all)."""
    sides = rig["sides"]
    for side in sides:
        if side["hand"] < 0:
            raise ViewmodelError(f"{path}: arms skeleton has no {side['label']} hand bone")
    any_fingers = [side["any_finger_name"] for side in sides]
    if any(any_fingers) and not all(any_fingers):
        raise ViewmodelError(f"{path}: arms skeleton has finger bones on only one hand")
    if all(any_fingers):
        for side in sides:
            if not side["complete_fingers"]:
                raise ViewmodelError(
                    f"{path}: {side['label']} hand has an incomplete finger rig")
    return rig


def validate_bind_matrices(bones, label):
    """Rejects non-finite or non-orthonormal pose-to-bone matrices."""
    tol = 2e-2
    for i, bone in enumerate(bones):
        m = getattr(bone, "pose_to_bone", None)
        try:
            rows = [[float(m[r][c]) for c in range(4)] for r in range(3)]
        except (TypeError, IndexError, ValueError):
            raise ViewmodelError(f"{label}: bone {i} ({bone.name}) has a malformed bind matrix")
        if not all(math.isfinite(x) for row in rows for x in row):
            raise ViewmodelError(f"{label}: bone {i} ({bone.name}) has a non-finite bind matrix")
        rot = [row[:3] for row in rows]
        for r in range(3):
            n = sum(x * x for x in rot[r])
            if abs(n - 1.0) > tol:
                raise ViewmodelError(f"{label}: bone {i} ({bone.name}) bind matrix is not orthonormal")
            for c in range(r + 1, 3):
                d = sum(rot[r][k] * rot[c][k] for k in range(3))
                if abs(d) > tol:
                    raise ViewmodelError(f"{label}: bone {i} ({bone.name}) bind matrix is not orthonormal")
        det = (rot[0][0] * (rot[1][1] * rot[2][2] - rot[1][2] * rot[2][1])
               - rot[0][1] * (rot[1][0] * rot[2][2] - rot[1][2] * rot[2][0])
               + rot[0][2] * (rot[1][0] * rot[2][1] - rot[1][1] * rot[2][0]))
        if not math.isfinite(det) or abs(det - 1.0) > tol:
            raise ViewmodelError(f"{label}: bone {i} ({bone.name}) bind matrix is not a rotation")


def merge_bone_map(weapon_bones, arm_bones, used_bones, rig, arms_path="<arms>"):
    """Strict arm bone -> weapon bone map.

    Every used core arm bone (including both hand bones) needs an exact weapon bone name.
    Finger bones and optional forearm twist bones (wrist, ulna) may follow the nearest
    ancestor that has an exact weapon bone name.
    Returns a list of weapon bone indices per arm bone; -1 means the bone is unused and unmatched.
    """
    validate_bind_matrices(weapon_bones, "weapon skeleton")
    validate_bind_matrices(arm_bones, arms_path)
    by_name = {b.name.lower(): i for i, b in enumerate(weapon_bones)}
    used = set(used_bones)
    for b in used:
        if not 0 <= b < len(arm_bones):
            raise ViewmodelError(f"{arms_path}: vertex refers to bone {b}, outside the {len(arm_bones)} arm bones")
    finger_indices = set()
    hand_indices = set()
    hand_side = {}
    for side in rig["sides"]:
        if side["hand"] >= 0:
            hand_indices.add(side["hand"])
            hand_side[side["hand"]] = side["label"]
        finger_indices.update(side["finger_bones"])

    def matched_bone(ab):
        cur = ab
        while cur >= 0:
            name = arm_bones[cur].name.lower()
            if name in by_name:
                return by_name[name]
            cur = arm_bones[cur].parent
        return -1

    out = []
    for ab, bone in enumerate(arm_bones):
        name = bone.name.lower()
        if name in by_name:
            out.append(by_name[name])
        elif ab in finger_indices or _is_helper_bone(name):
            target = matched_bone(ab)
            if target >= 0:
                out.append(target)
            elif ab in used:
                kind = "finger bone" if ab in finger_indices else "twist bone"
                raise ViewmodelError(
                    f"{arms_path}: {kind} '{name}' has no matching ancestor in the weapon skeleton")
            else:
                out.append(-1)
        elif ab in used or ab in hand_indices:
            role = f"{hand_side[ab]} hand bone" if ab in hand_side else "arm bone"
            raise ViewmodelError(
                f"{arms_path}: used {role} '{name}' has no exact match in the weapon skeleton")
        else:
            out.append(-1)
    for ab in used:
        if out[ab] < 0:
            raise ViewmodelError(f"{arms_path}: vertex bone '{arm_bones[ab].name}' has no weapon bone mapping")
    return out


def hand_profile(model, rig):
    """Per-hand triangle and vertex counts of a model, by its rigid bone assignments."""
    out = []
    for side in rig["sides"]:
        hand_set = side["bone_set"]
        finger_set = side["finger_bones"]
        hand_tris = finger_tris = hand_verts = finger_verts = 0
        for mesh in model.meshes:
            for v, b in zip(mesh.verts, mesh.bones):
                if b in hand_set:
                    hand_verts += 1
                    if b in finger_set:
                        finger_verts += 1
            for tri in mesh.tris:
                bs = {mesh.bones[v] for v in tri}
                if bs <= hand_set:
                    hand_tris += 1
                    if bs <= finger_set:
                        finger_tris += 1
        out.append({
            "hand_tris": hand_tris,
            "finger_tris": finger_tris,
            "hand_verts": hand_verts,
            "finger_verts": finger_verts,
        })
    return out


def check_both_hands(model, rig, path, require_fingers):
    prof = hand_profile(model, rig)
    for side, info in zip(rig["sides"], prof):
        if info["hand_tris"] <= 0:
            raise ViewmodelError(f"{path}: geometry is missing the {side['label']} hand")
        if require_fingers and info["finger_tris"] <= 0:
            raise ViewmodelError(f"{path}: geometry is missing {side['label']} hand fingers")
    return prof
