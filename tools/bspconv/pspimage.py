"""Turns RGBA images into PSP-native paletted textures: T8 (8-bit indexed), swizzled, with mip levels."""

import numpy as np
from PIL import Image

MIN_W = 16  # swizzle works on 16-byte x 8-row blocks, so a T8 level must be >= 16x8
MIN_H = 8
MAX_LEVELS = 5


class PspTexture:
    def __init__(self, width, height, clut, levels):
        self.width = width
        self.height = height
        self.clut = clut      # 256 * 4 bytes, RGBA (the PSP's 8888 byte order)
        self.levels = levels  # list of swizzled index bytes, largest first


def _pow2_floor(v):
    p = 1
    while p * 2 <= v:
        p *= 2
    return p


def swizzle(indices):
    """Reorders a 2D uint8 array into the PSP's 16x8 block layout, which the GE reads faster."""
    h, w = indices.shape
    return indices.reshape(h // 8, 8, w // 16, 16).transpose(0, 2, 1, 3).tobytes()


def _assign(pixels, palette):
    """Index of the closest palette entry for each RGBA pixel. pixels (N,4), palette (K,4)."""
    p = pixels.astype(np.float32)
    pal = palette.astype(np.float32)
    pal_sq = (pal * pal).sum(axis=1)
    out = np.empty(len(p), dtype=np.uint8)
    step = 8192
    for i in range(0, len(p), step):
        # |p - c|^2 = |p|^2 - 2 p.c + |c|^2; argmin ignores |p|^2
        d = pal_sq[None, :] - 2.0 * (p[i : i + step] @ pal.T)
        out[i : i + step] = d.argmin(axis=1)
    return out


def _nearest(pixels, palette):
    """Index of the closest palette entry for each RGBA pixel. pixels (N,4), palette (K,4)."""
    return _assign(pixels, palette)


def _refine_palette(pixels, palette, iterations=3):
    """A few k-means passes over a pixel sample: sharpens the palette without changing its size."""
    pal = palette.astype(np.float32).copy()
    if len(pal) == 0:
        return palette
    p = pixels.astype(np.float32)
    if len(p) > 4096:
        step = (len(p) + 4095) // 4096
        sample = p[::step]
    else:
        sample = p
    for _ in range(iterations):
        idx = _assign(sample, pal)
        counts = np.bincount(idx, minlength=len(pal))
        used = counts > 0
        if not used.any():
            break
        for c in range(4):
            sums = np.bincount(idx, weights=sample[:, c], minlength=len(pal))
            pal[used, c] = sums[used] / counts[used]
    return np.clip(np.rint(pal), 0, 255).astype(np.uint8)


def convert(img, max_dim, keep_alpha, max_levels=MAX_LEVELS):
    """RGBA PIL image -> PspTexture no larger than max_dim, with power-of-two sides."""
    w = max(MIN_W, min(max_dim, _pow2_floor(img.width)))
    h = max(MIN_H, min(max_dim, _pow2_floor(img.height)))
    base = img.convert("RGBA")
    if base.size != (w, h):
        base = base.resize((w, h), Image.Resampling.LANCZOS)
    if not keep_alpha:
        # Source often hides specular masks in alpha. Drop it so opaque surfaces stay opaque.
        base.putalpha(255)

    if keep_alpha:
        q = base.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        pal = np.array(q.getpalette("RGBA"), dtype=np.uint8).reshape(-1, 4)[:256]
        flat = np.asarray(base).reshape(-1, 4)
        pal = _refine_palette(flat, pal)
        idx = _nearest(flat, pal).reshape(h, w)
    else:
        rgb = base.convert("RGB")
        try:
            q = rgb.quantize(256, method=Image.Quantize.MEDIANCUT, kmeans=2, dither=Image.Dither.NONE)
        except TypeError:  # Pillow before k-means refinement
            q = rgb.quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        pal_rgb = np.array(q.getpalette("RGB"), dtype=np.uint8).reshape(-1, 3)[:256]
        pal = np.concatenate([pal_rgb, np.full((len(pal_rgb), 1), 255, np.uint8)], axis=1)
        idx = np.asarray(q, dtype=np.uint8)
    clut = np.zeros((256, 4), dtype=np.uint8)
    clut[: min(256, len(pal))] = pal[:256]

    levels = [swizzle(idx)]
    lw, lh = w, h
    while len(levels) < max_levels and lw // 2 >= MIN_W and lh // 2 >= MIN_H:
        lw, lh = lw // 2, lh // 2
        small = base.resize((lw, lh), Image.Resampling.BOX)
        idx = _nearest(np.array(small, dtype=np.uint8).reshape(-1, 4), clut).reshape(lh, lw)
        levels.append(swizzle(idx))
    return PspTexture(w, h, clut.tobytes(), levels)


def solid(rgb, alpha=255):
    """16x8 single-colour texture: the fallback for missing textures, and the water surface colour."""
    img = Image.new("RGBA", (MIN_W, MIN_H), tuple(int(c) for c in rgb) + (int(alpha),))
    return convert(img, MIN_W, alpha < 255)
