"""Texture pipeline for the converter rewrite: colour, linear resize, mips, palette, importance."""

from .color import (lab_to_rgb, lab_to_rgb8, linear_to_rgba8, linear_to_srgb, rgb_to_lab,
                    rgb8_to_lab, rgba8_to_linear, srgb_to_linear)
from .importance import (choose_texture_size, importance_score, normalize_role, role_for_material)
from .mipmap import MAX_LEVELS, MIN_H, MIN_W, build_mip_chain, clear_hidden_rgb, mip_sizes, pow2_floor
from .palette import (PspTexture, assign_rgba, convert, quantize_rgba, refine_palette, solid, swizzle)
from .resize import resize_array, resize_rgba

__all__ = [
    "MAX_LEVELS", "MIN_H", "MIN_W", "PspTexture", "assign_rgba", "build_mip_chain",
    "choose_texture_size", "clear_hidden_rgb", "convert", "importance_score", "lab_to_rgb",
    "lab_to_rgb8", "linear_to_rgba8", "linear_to_srgb", "mip_sizes", "normalize_role", "pow2_floor",
    "quantize_rgba", "refine_palette", "resize_array", "resize_rgba", "rgb8_to_lab", "rgb_to_lab",
    "role_for_material", "rgba8_to_linear", "solid", "srgb_to_linear", "swizzle",
]
