"""Texture size policy by role and visible area.

Roles describe how much screen space a surface gets. A hand or face material
keeps the full texture limit, while small repeated trim or distant props use
less. Sizes stay power-of-two friendly through the existing max_dim pipeline.
"""

import re

from .mipmap import pow2_floor

REFERENCE_AREA = 0.25
FULL_SCORE = 0.8
HALF_SCORE = 0.45

ROLE_WEIGHTS = {
    "hand": 1.4,
    "skin": 1.4,
    "face": 1.4,
    "ui": 1.1,
    "viewmodel": 1.0,
    "weapon": 1.0,
    "map": 1.0,
    "world": 1.0,
    "sky": 1.0,
    "static_prop": 0.9,
    "prop": 0.85,
    "model": 0.85,
    "water": 0.8,
    "decal": 0.6,
    "trim": 0.5,
    "detail": 0.4,
}

ROLE_ALIASES = {
    "hands": "hand",
    "arms": "hand",
    "character": "model",
    "npc": "model",
    "staticprop": "static_prop",
    "world": "map",
    "trimsheet": "trim",
}


def normalize_role(role):
    key = str(role or "").strip().lower().replace("-", "_")
    return ROLE_ALIASES.get(key, key)


def importance_score(role, screen_area=None, surface_area=None):
    """Relative priority of a texture; larger screen area raises low-priority roles."""
    weight = ROLE_WEIGHTS.get(normalize_role(role), ROLE_WEIGHTS["prop"])
    area = screen_area if screen_area is not None else (surface_area if surface_area is not None else REFERENCE_AREA)
    try:
        area = max(float(area), 1e-6)
    except (TypeError, ValueError):
        area = REFERENCE_AREA
    factor = (area / REFERENCE_AREA) ** 0.25
    factor = min(1.5, max(0.5, factor))
    return weight * factor


def choose_texture_size(role, base_limit, source_size=None, screen_area=None, surface_area=None,
                        min_size=16):
    """Largest side for one texture, never above base_limit or the source's own size.

    Full-priority roles (hands, faces, large map materials) keep base_limit. Small
    screen areas or low-priority roles step down to half or a quarter, with a floor
    of min_size.
    """
    base_limit = int(base_limit)
    if base_limit <= 0:
        return 0
    floor = max(1, int(min_size))
    base_limit = max(floor, base_limit)
    score = importance_score(role, screen_area=screen_area, surface_area=surface_area)
    if score >= FULL_SCORE:
        limit = base_limit
    elif score >= HALF_SCORE:
        limit = max(floor, base_limit // 2)
    else:
        limit = max(floor, base_limit // 4)
    if source_size is not None:
        try:
            source_max = max(int(source_size[0]), int(source_size[1]))
        except (TypeError, ValueError, IndexError):
            source_max = 0
        if source_max > 0:
            limit = min(limit, max(floor, pow2_floor(source_max)))
    return max(floor, min(base_limit, limit))


def role_for_material(name, default="map"):
    """Classifies a material path so skin, faces, trim and sky get their own limits."""
    path = str(name or "").lower().replace("\\", "/")
    parts = [part for part in path.split("/") if part]
    leaf = parts[-1] if parts else ""
    tokens = re.split(r"[^a-z0-9]+", path)
    token_set = {token for token in tokens if token}
    if "skybox" in path or path.startswith("sky") or leaf.startswith("sky"):
        return "sky"
    if (token_set & {"skin", "skins", "hand", "hands", "arm", "arms"}
            or any(token.startswith(("skin", "hand")) for token in tokens)):
        return "hand"
    if (token_set & {"face", "faces", "eye", "eyes"}
            or any(part.startswith(("face", "eye")) for part in parts)):
        return "face"
    if any(token.startswith("trim") for token in tokens):
        return "trim"
    if any(token.startswith("detail") for token in tokens):
        return "detail"
    if any(token.startswith("decal") for token in tokens):
        return "decal"
    if "water" in leaf or leaf.startswith("water_"):
        return "water"
    if ("viewmodel" in path or any(part.startswith(("v_", "c_")) for part in parts)
            or token_set & {"v", "c"}):
        return "viewmodel"
    return normalize_role(default)
