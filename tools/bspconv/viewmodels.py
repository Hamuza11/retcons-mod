"""First-person weapon models with hands, as static meshes.

GMod's c_ weapon models are animated, and the player's arms (c_arms_citizen.mdl) are a separate model
merged onto the weapon's skeleton. This module is a thin compatibility facade over bspconv.viewmodel:
the dedicated hand path picks the finest fingered arms LOD, protects both hands with their own
triangle budget, and merges arm bones strictly (no dropped or unposed vertices).
"""

from .viewmodel import (
    HAND_MIN_TRIS,
    HIGH_ARMS_TRIS,
    HIGH_DETAIL_MAX_TRIS,
    HIGH_WEAPON_TRIS,
    IDLE_ACTS,
    LOW_ARMS_TRIS,
    LOW_DETAIL_MAX_TRIS,
    LOW_DETAIL_ROOT_LOD,
    LOW_WEAPON_TRIS,
    ViewmodelError,
    hand_profile,
    hand_rig,
    load_arms_model,
    load_arms_only,
    load_viewmodel,
    load_viewmodel_parts,
    merge_bone_map,
    validate_hand_rig,
    viewmodel_arms_budget,
    viewmodel_budgets,
    viewmodel_weapon_budget,
)
