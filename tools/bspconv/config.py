"""Converter presets and the converter version, in one place.

A preset sets texture limits, triangle budgets, animation rates and map cell/grid
limits. The old ``high`` and ``low`` names keep their original values, so older
commands and engine files (``.pmap`` and ``.low.pmap``) stay compatible. The
``ultra-low`` preset writes the low-detail suffix and ``balanced`` writes the
full-detail suffix; each preset also has per-role overrides in its sub-tables.
"""

import copy

CONVERTER_VERSION = "2.0.0"

PRESET_ORDER = ("ultra-low", "low", "balanced", "high")
PRESET_NAMES = PRESET_ORDER

# Engine tier: "low" writes .low files (PSP-1000 detail), "high" writes full files.
PRESETS = {
    "ultra-low": {
        "label": "Ultra Low",
        "tier": "low",
        "id": 0,
        "map": {
            "tex": 32, "grid_min": 512.0, "grid_max": 2048.0, "light_error": 48.0,
            "disp_power": 1, "cell": 4096.0, "fog_end": 3000.0, "sky": 32,
            "full_tex": 128, "full_prop_tex": 32,
        },
        "prop": {
            "tex": 32, "max_tris": 180, "root_lod": 3,
            "vehicle_max_tris": 400, "vehicle_root_lod": 2,
            "viewmodel_max_tris": 420, "viewmodel_root_lod": 2,
            "static_max_tris": 120, "static_tex": 32,
        },
        "viewmodel": {
            "tex": 32, "skin_tex": 64, "weapon_tris": 180, "arms_tris": 240,
            "max_tris": 420, "root_lod": 2, "idle_fps": 3.0, "idle_max": 12,
            "fps": 8.0, "max": 20,
        },
        "npc": {
            "tex": 32, "max_tris": 300, "root_lod": 3, "fps": 10.0,
            "max_frames": 24, "gesture_fps": 10.0, "fingers": False,
        },
        "animation_rate": 8.0,
        "sounds_rate": 44100,
    },
    "low": {
        "label": "Low",
        "tier": "low",
        "id": 0,
        "map": {
            "tex": 64, "grid_min": 256.0, "grid_max": 1024.0, "light_error": 32.0,
            "disp_power": 2, "cell": 2048.0, "fog_end": 4000.0, "sky": 64,
            "full_tex": 128, "full_prop_tex": 64,
        },
        "prop": {
            "tex": 64, "max_tris": 300, "root_lod": 2,
            "vehicle_max_tris": 600, "vehicle_root_lod": 1,
            "viewmodel_max_tris": 640, "viewmodel_root_lod": 1,
            "static_max_tris": 180, "static_tex": 32,
        },
        "viewmodel": {
            "tex": 64, "skin_tex": 128, "weapon_tris": 280, "arms_tris": 360,
            "max_tris": 640, "root_lod": 1, "idle_fps": 4.0, "idle_max": 16,
            "fps": 10.0, "max": 24,
        },
        "npc": {
            "tex": 64, "max_tris": 450, "root_lod": 2, "fps": 12.0,
            "max_frames": 32, "gesture_fps": 12.0, "fingers": False,
        },
        "animation_rate": 10.0,
        "sounds_rate": 44100,
    },
    "balanced": {
        "label": "Balanced",
        "tier": "high",
        "id": 1,
        "map": {
            "tex": 128, "grid_min": 192.0, "grid_max": 768.0, "light_error": 22.0,
            "disp_power": 2, "cell": 1536.0, "fog_end": 5000.0, "sky": 128,
            "full_tex": 512, "full_prop_tex": 128,
        },
        "prop": {
            "tex": 128, "max_tris": 500, "root_lod": 1,
            "vehicle_max_tris": 600, "vehicle_root_lod": 1,
            "viewmodel_max_tris": 640, "viewmodel_root_lod": 1,
            "static_max_tris": 320, "static_tex": 64,
        },
        "viewmodel": {
            "tex": 128, "skin_tex": 128, "weapon_tris": 280, "arms_tris": 360,
            "max_tris": 640, "root_lod": 1, "idle_fps": 6.0, "idle_max": 24,
            "fps": 15.0, "max": 36,
        },
        "npc": {
            "tex": 128, "max_tris": 600, "root_lod": 1, "fps": 12.0,
            "max_frames": 40, "gesture_fps": 12.0, "fingers": True, "ragdolls": True,
        },
        "animation_rate": 15.0,
        "sounds_rate": 44100,
    },
    "high": {
        "label": "High",
        "tier": "high",
        "id": 1,
        "map": {
            "tex": 128, "grid_min": 128.0, "grid_max": 512.0, "light_error": 14.0,
            "disp_power": 3, "cell": 1024.0, "fog_end": 6000.0, "sky": 256,
            "full_tex": 512, "full_prop_tex": 256,
        },
        "prop": {
            "tex": 128, "max_tris": 800, "root_lod": 0,
            "vehicle_max_tris": 600, "vehicle_root_lod": 1,
            "viewmodel_max_tris": 800, "viewmodel_root_lod": 0,
            "static_max_tris": 500, "static_tex": 64,
        },
        "viewmodel": {
            "tex": 128, "skin_tex": 256, "weapon_tris": 450, "arms_tris": 350,
            "max_tris": 800, "root_lod": 0, "idle_fps": 10.0, "idle_max": 40,
            "fps": 20.0, "max": 48,
        },
        "npc": {
            "tex": 128, "max_tris": 1000, "root_lod": 0, "fps": 15.0,
            "max_frames": 48, "gesture_fps": 15.0, "fingers": True,
        },
        "animation_rate": 20.0,
        "sounds_rate": 44100,
    },
}

_ALIASES = {
    "ultra-low": "ultra-low",
    "ultra_low": "ultra-low",
    "low": "low",
    "balanced": "balanced",
    "high": "high",
}


def normalize_preset(name):
    """Canonical preset key for a name, or raise ValueError."""
    key = str(name or "").strip().lower()
    if key in _ALIASES:
        return _ALIASES[key]
    raise ValueError(f"unknown preset {name!r} (use one of: {', '.join(PRESET_ORDER)})")


def preset(name):
    """A copy of one preset table."""
    return copy.deepcopy(PRESETS[normalize_preset(name)])


def preset_label(name):
    return PRESETS[normalize_preset(name)]["label"]


def engine_tier(name):
    """'low' or 'high': which engine file suffix a preset uses."""
    return PRESETS[normalize_preset(name)]["tier"]


def preset_suffix(name):
    """Output suffix for a preset ('' for full detail, '.low' for low detail)."""
    return ".low" if engine_tier(name) == "low" else ""


def preset_targets(name, include_ps2=False):
    """List of build target names for a CLI choice ('both' or a preset/tier)."""
    if name in (None, "both"):
        return ["high", "low", "ps2"] if include_ps2 else ["high", "low"]
    if name == "ps2":
        return ["ps2"]
    return [normalize_preset(name)]


def map_tiers():
    out = {}
    for name in PRESET_ORDER:
        row = copy.deepcopy(PRESETS[name]["map"])
        row["id"] = PRESETS[name]["id"]
        out[name] = row
    return out


def prop_tiers():
    out = {}
    for name in PRESET_ORDER:
        p = PRESETS[name]
        row = copy.deepcopy(p["prop"])
        row["engine_tier"] = p["tier"]
        out[name] = row
    return out


def viewmodel_tiers():
    return {name: copy.deepcopy(PRESETS[name]["viewmodel"]) for name in PRESET_ORDER}


def npc_tiers():
    out = {name: copy.deepcopy(PRESETS[name]["npc"]) for name in PRESET_ORDER}
    low = copy.deepcopy(out["low"])
    low["ragdolls"] = True
    out["ps2"] = low
    return out
