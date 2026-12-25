"""Turns RGBA images into PSP-native paletted textures: T8 (8-bit indexed), swizzled, with mip levels.

Compatibility facade over bspconv.texture: linear-light resize and mips, perceptual
alpha-aware palette quantisation, and the PSP 16x8 block swizzle.
"""

from PIL import Image

from .texture import mipmap as _mipmap
from .texture import palette as _palette
from .texture import resize as _resize

MIN_W = _mipmap.MIN_W
MIN_H = _mipmap.MIN_H
MAX_LEVELS = _mipmap.MAX_LEVELS

PspTexture = _palette.PspTexture
swizzle = _palette.swizzle
convert = _palette.convert
solid = _palette.solid


def _pow2_floor(v):
    return _mipmap.pow2_floor(v)


def _assign(pixels, palette):
    """Perceptual alpha-aware nearest palette index for each RGBA pixel."""
    return _palette.assign_rgba(pixels, palette)


def _nearest(pixels, palette):
    return _palette.assign_rgba(pixels, palette)


def _refine_palette(pixels, palette, iterations=3):
    return _palette.refine_palette(pixels, palette, iterations=iterations)


def _resize_rgba(img, size, resample):
    """RGBA resize with premultiplied alpha, filtered in linear light."""
    return _resize.resize_rgba(img, size, resample, keep_alpha=True)


def _resize_alpha(arr, size, resample):
    """Float RGBA (0..255) resize compatibility helper; returns a PIL RGBA image."""
    import numpy as np

    arr8 = np.clip(np.asarray(arr, dtype=np.float32), 0, 255).astype(np.uint8)
    return _resize.resize_rgba(Image.fromarray(arr8, "RGBA"), size, resample, keep_alpha=True)
