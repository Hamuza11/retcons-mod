"""Mipmap sizes and linear-light mip chain building for PSP T8 textures."""

import numpy as np
from PIL import Image

from .resize import resize_rgba

MIN_W = 16  # PSP swizzle works on 16-byte x 8-row blocks, so a T8 level must be >= 16x8
MIN_H = 8
MAX_LEVELS = 5


def pow2_floor(v):
    p = 1
    while p * 2 <= v:
        p *= 2
    return p


def mip_sizes(width, height, max_levels=MAX_LEVELS):
    """[(w, h), ...] largest first, halving while both sides stay at the T8 minimum."""
    sizes = [(int(width), int(height))]
    while len(sizes) < max_levels:
        w, h = sizes[-1]
        nw, nh = w // 2, h // 2
        if nw < MIN_W or nh < MIN_H:
            break
        sizes.append((nw, nh))
    return sizes


def build_mip_chain(base_img, max_levels=MAX_LEVELS, keep_alpha=True):
    """PIL RGBA images, largest first, each filtered in linear light with a box filter."""
    base = base_img.convert("RGBA")
    sizes = mip_sizes(base.width, base.height, max_levels)
    images = [base]
    for size in sizes[1:]:
        images.append(resize_rgba(base, size, Image.Resampling.BOX, keep_alpha))
    return images


def clear_hidden_rgb(img):
    """Make fully transparent pixels identical so they use one palette entry."""
    arr = np.array(img.convert("RGBA"), dtype=np.uint8)
    arr[arr[..., 3] == 0, :3] = 0
    return Image.fromarray(arr, "RGBA")
