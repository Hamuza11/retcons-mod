"""PSP T8 palette quantisation and swizzling.

Palette selection minimises a perceptual error in CIE Lab plus an alpha term, so
transparent pixels and partially transparent edges keep their own entries. The
base image and every mip level share one 256-entry CLUT, as the PSP requires.
"""

import numpy as np
from PIL import Image

from .color import lab_to_rgb8, rgb8_to_lab
from .mipmap import MAX_LEVELS, MIN_H, MIN_W, clear_hidden_rgb, mip_sizes, pow2_floor
from .resize import resize_rgba

ALPHA_WEIGHT = 100.0
_CHUNK = 4096


class PspTexture:
    def __init__(self, width, height, clut, levels):
        self.width = width
        self.height = height
        self.clut = clut      # 256 * 4 bytes, RGBA (the PSP's 8888 byte order)
        self.levels = levels  # list of swizzled index bytes, largest first


def _pow2_floor(v):
    return pow2_floor(v)


def swizzle(indices):
    """Reorders a 2D uint8 array into the PSP's 16x8 block layout."""
    indices = np.ascontiguousarray(indices, dtype=np.uint8)
    if indices.ndim != 2:
        raise ValueError("swizzle expects a 2D index array")
    h, w = indices.shape
    if h % 8 or w % 16:
        raise ValueError(f"T8 swizzle needs width multiple of 16 and height multiple of 8, got {w}x{h}")
    return indices.reshape(h // 8, 8, w // 16, 16).transpose(0, 2, 1, 3).tobytes()


def _clean(pixels):
    p = np.asarray(pixels, dtype=np.uint8).reshape(-1, 4).copy()
    p[p[:, 3] == 0, :3] = 0
    return p


def _features(pixels):
    p = _clean(pixels)
    lab = rgb8_to_lab(p[:, :3])
    alpha = p[:, 3].astype(np.float32) * (ALPHA_WEIGHT / 255.0)
    return np.column_stack((lab, alpha)).astype(np.float32), p


def _features_to_rgba(centers):
    c = np.asarray(centers, dtype=np.float32).reshape(-1, 4)
    out = np.empty((len(c), 4), dtype=np.uint8)
    out[:, :3] = lab_to_rgb8(c[:, :3])
    out[:, 3] = np.clip(np.rint(np.clip(c[:, 3] / ALPHA_WEIGHT, 0.0, 1.0) * 255.0), 0, 255).astype(np.uint8)
    out[out[:, 3] == 0, :3] = 0
    return out


def _nearest_features(features, centers):
    out = np.empty(len(features), dtype=np.int32)
    c2 = (centers * centers).sum(axis=1)
    for i in range(0, len(features), _CHUNK):
        block = features[i:i + _CHUNK]
        d = c2[None, :] - 2.0 * (block @ centers.T)
        out[i:i + _CHUNK] = d.argmin(axis=1)
    return out


def _distance(features, centers):
    if len(centers) == 0:
        raise ValueError("palette has no entries")
    return _nearest_features(features, centers)


def assign_rgba(pixels, palette):
    """Perceptual alpha-aware nearest palette index for each RGBA pixel."""
    pf, _clean_p = _features(pixels)
    cf, _clean_pal = _features(palette)
    if len(pf) == 0:
        return np.zeros((0,), dtype=np.uint8)
    idx = _distance(pf, cf)
    if np.max(idx) > 255:
        raise ValueError("T8 palette has more than 256 entries")
    return idx.astype(np.uint8)


def _assign(pixels, palette):
    return assign_rgba(pixels, palette)


def _nearest(pixels, palette):
    return assign_rgba(pixels, palette)


def _assign_image(arr, palette, keep_alpha=True):
    h, w = arr.shape[:2]
    p = arr.reshape(-1, 4)
    if not keep_alpha:
        p = p.copy()
        p[:, 3] = 255
    idx = _distance(_features(p)[0], _features(palette)[0]).reshape(h, w)
    if keep_alpha:
        mask = arr[..., 3] == 0
        if mask.any():
            pal = _clean(palette)
            zero = np.flatnonzero((pal[:, 3] == 0) & (pal[:, :3].sum(axis=1) == 0))
            if len(zero):
                idx[mask] = int(zero[0])
    return idx.astype(np.uint8)


def _sample(pixels, limit=4096):
    p = _clean(pixels)
    if len(p) > limit:
        step = (len(p) + limit - 1) // limit
        p = p[::step][:limit]
    return p


def refine_palette(pixels, palette, iterations=3):
    """Refines RGBA palette entries in Lab + alpha feature space."""
    pal = _clean(palette)
    if len(pal) == 0:
        return pal
    sample = _sample(pixels)
    centers = _features(pal)[0]
    had_transparent = bool(np.any(pal[:, 3] == 0))
    if had_transparent and not np.any(sample[:, 3] == 0):
        sample = np.vstack([sample, np.zeros((1, 4), np.uint8)])
    sample_features = _features(sample)[0]
    for _ in range(max(0, int(iterations))):
        if len(sample_features) == 0:
            break
        idx = _nearest_features(sample_features, centers)
        counts = np.bincount(idx, minlength=len(centers))
        sums = np.zeros_like(centers)
        np.add.at(sums, idx, sample_features)
        used = counts > 0
        centers[used] = sums[used] / counts[used, None]
    return _features_to_rgba(centers)


def _pillow_seed(pixels, limit, keep_alpha):
    if keep_alpha:
        img = Image.fromarray(pixels.reshape(1, -1, 4), "RGBA")
        q = img.quantize(limit, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        raw = q.getpalette("RGBA") or []
        if not raw:
            return np.zeros((0, 4), np.uint8)
        return np.array(raw, dtype=np.uint8).reshape(-1, 4)[:limit]
    img = Image.fromarray(pixels[:, :3].reshape(1, -1, 3), "RGB")
    try:
        q = img.quantize(limit, method=Image.Quantize.MEDIANCUT, kmeans=2, dither=Image.Dither.NONE)
    except TypeError:
        q = img.quantize(limit, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    raw = q.getpalette("RGB") or []
    if not raw:
        return np.zeros((0, 4), np.uint8)
    rgb = np.array(raw, dtype=np.uint8).reshape(-1, 3)[:limit]
    out = np.zeros((len(rgb), 4), np.uint8)
    out[:, :3] = rgb
    out[:, 3] = 255
    return out


def quantize_rgba(pixels, limit=256, keep_alpha=True, iterations=3):
    """Builds up to limit palette colours. Returns (palette (limit,4), exact indices or None).

    When the image has no more colours than the limit the exact colours are kept and
    the pixel indices are returned directly. Otherwise perceptual k-means refines a
    Pillow seed in Lab + alpha space. Fully transparent pixels get one reserved entry.
    """
    limit = int(limit)
    if not 1 <= limit <= 256:
        raise ValueError("palette limit must be 1 to 256")
    p = _clean(pixels)
    if len(p) == 0:
        return np.zeros((limit, 4), np.uint8), np.zeros((0,), np.int32)
    if not keep_alpha:
        p[:, 3] = 255
    _uniq, inverse = np.unique(p, axis=0, return_inverse=True)
    if len(_uniq) <= limit:
        palette = np.zeros((limit, 4), np.uint8)
        palette[:len(_uniq)] = _uniq
        return palette, inverse.astype(np.int32)
    has_transparent = bool(keep_alpha and np.any(p[:, 3] == 0))
    reserved = limit - 1 if has_transparent else None
    palette = np.zeros((limit, 4), np.uint8)
    seed = _pillow_seed(p, limit, keep_alpha)
    if len(seed):
        palette[:min(limit, len(seed))] = seed[:limit]
    else:
        palette[:min(limit, len(p))] = p[:min(limit, len(p))]
    if not keep_alpha:
        palette[:, 3] = 255
    if reserved is not None:
        palette[reserved] = (0, 0, 0, 0)
    centers = _features(palette)[0]
    sample = _sample(p)
    if has_transparent and not np.any(sample[:, 3] == 0):
        sample = np.vstack([sample, np.zeros((1, 4), np.uint8)])
    sample_features = _features(sample)[0]
    for _ in range(max(0, int(iterations))):
        idx = _nearest_features(sample_features, centers)
        counts = np.bincount(idx, minlength=limit)
        sums = np.zeros_like(centers)
        np.add.at(sums, idx, sample_features)
        used = counts > 0
        centers[used] = sums[used] / counts[used, None]
        if reserved is not None:
            centers[reserved] = 0.0
    palette = _features_to_rgba(centers)
    if not keep_alpha:
        palette[:, 3] = 255
    if reserved is not None:
        palette[reserved] = (0, 0, 0, 0)
    return palette, None


def convert(img, max_dim, keep_alpha, max_levels=MAX_LEVELS):
    """PIL RGBA image -> PspTexture no larger than max_dim, with power-of-two sides.

    Resizing and mips are filtered in linear light; the palette is chosen once on
    the base level with perceptual alpha-aware error and reused by all mips.
    """
    max_dim = int(max_dim)
    if max_dim <= 0:
        raise ValueError("max_dim must be positive")
    src = img.convert("RGBA")
    w = max(MIN_W, min(max_dim, pow2_floor(src.width)))
    h = max(MIN_H, min(max_dim, pow2_floor(src.height)))
    base = resize_rgba(src, (w, h), Image.Resampling.LANCZOS, keep_alpha=bool(keep_alpha))
    if keep_alpha:
        base = clear_hidden_rgb(base)
    base_arr = np.asarray(base, dtype=np.uint8)
    palette, exact = quantize_rgba(base_arr.reshape(-1, 4), 256, bool(keep_alpha))
    if exact is not None:
        idx = exact.astype(np.uint8).reshape(h, w)
        if keep_alpha:
            mask = base_arr[..., 3] == 0
            if mask.any():
                zero = np.flatnonzero((palette[:, 3] == 0) & (palette[:, :3].sum(axis=1) == 0))
                if len(zero):
                    idx[mask] = int(zero[0])
    else:
        idx = _assign_image(base_arr, palette, bool(keep_alpha))
    clut = np.zeros((256, 4), np.uint8)
    clut[:min(256, len(palette))] = palette[:256]
    levels = [swizzle(idx)]
    lw, lh = w, h
    while len(levels) < max_levels and lw // 2 >= MIN_W and lh // 2 >= MIN_H:
        lw, lh = lw // 2, lh // 2
        small = resize_rgba(base, (lw, lh), Image.Resampling.BOX, keep_alpha=bool(keep_alpha))
        if keep_alpha:
            small = clear_hidden_rgb(small)
        idx = _assign_image(np.asarray(small, dtype=np.uint8), palette, bool(keep_alpha))
        levels.append(swizzle(idx))
    return PspTexture(w, h, clut.tobytes(), levels)


def solid(rgb, alpha=255):
    """16x8 single-colour texture: the fallback for missing textures, and the water surface colour."""
    img = Image.new("RGBA", (MIN_W, MIN_H), tuple(int(c) for c in rgb) + (int(alpha),))
    return convert(img, MIN_W, alpha < 255)
