"""Dedicated first-person weapon, arms and hand path (rewrite phase 3-4)."""

from .bones import ViewmodelError, hand_profile, hand_rig, merge_bone_map, validate_hand_rig
from .hands import (
    HAND_MIN_TRIS,
    HIGH_ARMS_TRIS,
    HIGH_DETAIL_MAX_TRIS,
    HIGH_WEAPON_TRIS,
    IDLE_ACTS,
    LOW_ARMS_TRIS,
    LOW_DETAIL_MAX_TRIS,
    LOW_DETAIL_ROOT_LOD,
    LOW_WEAPON_TRIS,
    load_arms_model,
    load_arms_only,
    load_viewmodel,
    load_viewmodel_parts,
    merge_arms,
    viewmodel_arms_budget,
    viewmodel_budgets,
    viewmodel_weapon_budget,
)

__all__ = [
    "HAND_MIN_TRIS", "HIGH_ARMS_TRIS", "HIGH_DETAIL_MAX_TRIS", "HIGH_WEAPON_TRIS", "IDLE_ACTS",
    "LOW_ARMS_TRIS", "LOW_DETAIL_MAX_TRIS", "LOW_DETAIL_ROOT_LOD", "LOW_WEAPON_TRIS",
    "ViewmodelError", "hand_profile", "hand_rig", "load_arms_model", "load_arms_only",
    "load_viewmodel", "load_viewmodel_parts", "merge_arms", "merge_bone_map", "validate_hand_rig",
    "viewmodel_arms_budget", "viewmodel_budgets", "viewmodel_weapon_budget",
]
