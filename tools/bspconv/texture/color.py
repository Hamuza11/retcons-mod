"""Colour transfer and perceptual colour helpers.

Images from VTF files and Pillow are sRGB-encoded. Resizing, mip filtering and
quantisation work in linear light, and palette matching uses CIE Lab plus alpha.
Nothing here touches PSP palette layout; that lives in palette.py.
"""

import numpy as np

# D65 reference white and the sRGB <-> XYZ matrices.
_WHITE = np.array([0.95047, 1.0, 1.08883], dtype=np.float32)
_RGB_TO_XYZ = np.array([
    [0.4124564, 0.3575761, 0.1804375],
    [0.2126729, 0.7151522, 0.0721750],
    [0.0193339, 0.1191920, 0.9503041],
], dtype=np.float32)
_XYZ_TO_RGB = np.linalg.inv(_RGB_TO_XYZ.astype(np.float64)).astype(np.float32)
_LAB_EPS = (6.0 / 29.0) ** 3
_LAB_K = 3.0 * (6.0 / 29.0) ** 2


def srgb_to_linear(value):
    """sRGB 0..1 -> linear 0..1, using the sRGB piecewise transfer curve."""
    c = np.clip(np.asarray(value, dtype=np.float32), 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92,
                    ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(value):
    """Linear 0..1 -> sRGB 0..1, using the sRGB piecewise transfer curve."""
    c = np.clip(np.asarray(value, dtype=np.float32), 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92,
                    1.055 * np.power(c, 1.0 / 2.4) - 0.055).astype(np.float32)


def rgba8_to_linear(arr):
    """uint8 sRGB RGBA -> float32 RGBA with linear RGB and linear 0..1 alpha."""
    a = np.asarray(arr, dtype=np.float32) / 255.0
    out = a.copy()
    out[..., :3] = srgb_to_linear(a[..., :3])
    out[..., 3] = np.clip(a[..., 3], 0.0, 1.0)
    return out


def linear_to_rgba8(arr):
    """float32 RGBA (linear RGB, 0..1 alpha) -> uint8 sRGB RGBA."""
    a = np.asarray(arr, dtype=np.float32)
    out = np.empty(a.shape[:-1] + (4,), dtype=np.uint8)
    out[..., :3] = np.clip(np.rint(linear_to_srgb(a[..., :3]) * 255.0), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.rint(np.clip(a[..., 3], 0.0, 1.0) * 255.0), 0, 255).astype(np.uint8)
    return out


def _lab_f(t):
    return np.where(t > _LAB_EPS, np.cbrt(t), t / _LAB_K + 4.0 / 29.0)


def _lab_f_inv(t):
    return np.where(t > 6.0 / 29.0, t ** 3, _LAB_K * (t - 4.0 / 29.0))


def rgb_to_lab(rgb):
    """sRGB 0..1 float array (..., 3) -> CIE Lab D65 float32."""
    lin = srgb_to_linear(rgb)
    xyz = lin @ _RGB_TO_XYZ.T / _WHITE
    f = _lab_f(xyz)
    lab = np.empty_like(f)
    lab[..., 0] = 116.0 * f[..., 1] - 16.0
    lab[..., 1] = 500.0 * (f[..., 0] - f[..., 1])
    lab[..., 2] = 200.0 * (f[..., 1] - f[..., 2])
    return lab.astype(np.float32)


def lab_to_rgb(lab):
    """CIE Lab D65 (..., 3) -> sRGB 0..1 float32."""
    lab = np.asarray(lab, dtype=np.float32)
    fy = (lab[..., 0] + 16.0) / 116.0
    fx = fy + lab[..., 1] / 500.0
    fz = fy - lab[..., 2] / 200.0
    f = np.stack([fx, fy, fz], axis=-1)
    xyz = _lab_f_inv(f) * _WHITE
    lin = xyz @ _XYZ_TO_RGB.T
    return linear_to_srgb(np.clip(lin, 0.0, 1.0))


def rgb8_to_lab(rgb8):
    """uint8 sRGB (..., 3) -> CIE Lab."""
    return rgb_to_lab(np.asarray(rgb8, dtype=np.float32) / 255.0)


def lab_to_rgb8(lab):
    """CIE Lab (..., 3) -> uint8 sRGB."""
    return np.clip(np.rint(lab_to_rgb(lab) * 255.0), 0, 255).astype(np.uint8)
