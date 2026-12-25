"""Gamma-correct image resizing in linear light with premultiplied alpha."""

import numpy as np
from PIL import Image

from .color import linear_to_rgba8, rgba8_to_linear


def _resize_plane(plane, size, resample):
    img = Image.fromarray(np.ascontiguousarray(plane, dtype=np.float32), mode="F")
    try:
        out = img.resize(size, resample)
    except ValueError:
        out = img.resize(size, Image.Resampling.BICUBIC)
    return np.asarray(out, dtype=np.float32)


def resize_array(arr, size, resample=Image.Resampling.LANCZOS, keep_alpha=True):
    """Resize uint8 sRGB RGBA (h, w, 4) to size=(w, h) in linear light.

    RGB is converted to linear light and premultiplied by alpha before filtering, so
    transparent colours cannot bleed into edges or lower mips. When keep_alpha is False
    the alpha channel is ignored and the result is opaque.
    """
    arr = np.asarray(arr, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError("resize_array expects an (h, w, 4) RGBA array")
    w, h = int(size[0]), int(size[1])
    if w <= 0 or h <= 0:
        raise ValueError("resize size must be positive")
    if arr.shape[1] == w and arr.shape[0] == h:
        out = arr.copy()
        if not keep_alpha:
            out[..., 3] = 255
        return out
    lin = rgba8_to_linear(arr)
    rgb = lin[..., :3]
    alpha = lin[..., 3:4]
    if keep_alpha:
        prem = rgb * alpha
        rgb_out = np.stack([_resize_plane(prem[..., c], (w, h), resample)
                            for c in range(3)], axis=-1)
        alpha_out = np.clip(_resize_plane(alpha[..., 0], (w, h), resample), 0.0, 1.0)[..., None]
        rgb_out = np.divide(rgb_out, alpha_out, out=np.zeros_like(rgb_out), where=alpha_out > 1e-6)
    else:
        rgb_out = np.stack([_resize_plane(rgb[..., c], (w, h), resample)
                            for c in range(3)], axis=-1)
        alpha_out = np.ones((h, w, 1), dtype=np.float32)
    out = np.empty((h, w, 4), dtype=np.float32)
    out[..., :3] = np.clip(rgb_out, 0.0, 1.0)
    out[..., 3] = alpha_out[..., 0]
    return linear_to_rgba8(out)


def resize_rgba(img, size, resample=Image.Resampling.LANCZOS, keep_alpha=True):
    """PIL RGBA image -> resized PIL RGBA image in linear light."""
    src = img.convert("RGBA")
    arr = np.asarray(src, dtype=np.uint8)
    out = resize_array(arr, size, resample, keep_alpha)
    return Image.fromarray(out, "RGBA")
