"""Strict Valve Texture Format (.vtf) reader.

Checks magic, version, header and mip bounds before decoding. Mip levels are
stored smallest first in the file; decode() returns a PIL RGBA image at one mip,
frame, face and depth slice. Float formats are linear and get sRGB encoding for RGB;
alpha always stays linear. Sampling and palette work live in texture/.
"""

import math
import struct

import numpy as np
from PIL import Image

from .errors import SourceFormatError, need
from ..texture.color import linear_to_srgb, srgb_to_linear

FMT_RGBA8888 = 0
FMT_ABGR8888 = 1
FMT_RGB888 = 2
FMT_BGR888 = 3
FMT_RGB565 = 4
FMT_I8 = 5
FMT_IA88 = 6
FMT_A8 = 8
FMT_RGB888_BLUESCREEN = 9
FMT_BGR888_BLUESCREEN = 10
FMT_ARGB8888 = 11
FMT_BGRA8888 = 12
FMT_DXT1 = 13
FMT_DXT3 = 14
FMT_DXT5 = 15
FMT_BGRX8888 = 16
FMT_BGR565 = 17
FMT_BGRX5551 = 18
FMT_BGRA4444 = 19
FMT_DXT1_ONEBITALPHA = 20
FMT_BGRA5551 = 21
FMT_UV88 = 22
FMT_UVWQ8888 = 23
FMT_RGBA16161616F = 24
FMT_RGBA16161616 = 25
FMT_UVLX8888 = 26
FMT_R32F = 27
FMT_RGB323232F = 28
FMT_RGBA32323232F = 29

_BPP = {
    FMT_RGBA8888: 4, FMT_ABGR8888: 4, FMT_RGB888: 3, FMT_BGR888: 3, FMT_RGB565: 2, FMT_I8: 1, FMT_IA88: 2,
    FMT_A8: 1, FMT_RGB888_BLUESCREEN: 3, FMT_BGR888_BLUESCREEN: 3, FMT_ARGB8888: 4, FMT_BGRA8888: 4,
    FMT_BGRX8888: 4, FMT_BGR565: 2, FMT_BGRX5551: 2, FMT_BGRA4444: 2, FMT_BGRA5551: 2, FMT_UV88: 2,
    FMT_UVWQ8888: 4, FMT_RGBA16161616F: 8, FMT_RGBA16161616: 8, FMT_UVLX8888: 4,
    FMT_R32F: 4, FMT_RGB323232F: 12, FMT_RGBA32323232F: 16,
}
_DXT_BLOCK = {FMT_DXT1: 8, FMT_DXT1_ONEBITALPHA: 8, FMT_DXT3: 16, FMT_DXT5: 16}
SUPPORTED_FORMATS = frozenset(_BPP) | frozenset(_DXT_BLOCK)

# 7.3+ resource tags
RSRC_HIGH_RES = b"\x30\x00\x00"
TEXTUREFLAGS_ENVMAP = 0x4000
MAX_DIM = 16384
MAX_MIPS = 16
MAX_RESOURCES = 4096


def _mip_size(fmt, w, h):
    if fmt in _DXT_BLOCK:
        return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * _DXT_BLOCK[fmt]
    if fmt in _BPP:
        return w * h * _BPP[fmt]
    raise ValueError(f"unsupported VTF format {fmt}")


class VtfFile:
    def __init__(self, data, path="<vtf>"):
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise SourceFormatError(f"{path}: VTF data is not bytes")
        self.path = path
        self.data = data
        if len(data) < 16 or data[:4] != b"VTF\0":
            raise SourceFormatError(f"{path}: not a VTF file (bad magic)")
        major, minor, header_size = struct.unpack_from("<III", data, 4)
        if major != 7 or minor > 5:
            raise SourceFormatError(f"{path}: unsupported VTF version {major}.{minor}")
        self.version = (major, minor)
        min_header = 80 if minor >= 2 else 64
        need(data, 0, min_header, path, "VTF header")
        if header_size < 64 or header_size > len(data):
            raise SourceFormatError(
                f"{path}: VTF header size {header_size} is outside the {len(data)}-byte file")
        self.header_size = header_size
        self.width, self.height, self.flags, self.frames, self.first_frame = struct.unpack_from(
            "<HHIHH", data, 16)
        if not (0 < self.width <= MAX_DIM and 0 < self.height <= MAX_DIM):
            raise SourceFormatError(f"{path}: invalid VTF size {self.width}x{self.height}")
        if self.frames <= 0:
            raise SourceFormatError(f"{path}: VTF has no frames")
        reflectivity = struct.unpack_from("<3f", data, 32)
        if not all(math.isfinite(v) for v in reflectivity):
            raise SourceFormatError(f"{path}: VTF reflectivity contains a non-finite value")
        self.reflectivity = reflectivity
        self.format = struct.unpack_from("<i", data, 52)[0]
        if self.format not in SUPPORTED_FORMATS:
            raise SourceFormatError(f"{path}: unsupported VTF format {self.format}")
        self.mip_count = data[56]
        if not 1 <= self.mip_count <= MAX_MIPS:
            raise SourceFormatError(f"{path}: invalid VTF mip count {self.mip_count}")
        self.low_format = struct.unpack_from("<i", data, 57)[0]
        self.low_w, self.low_h = data[61], data[62]
        low_size = 0
        if self.low_format >= 0 and (self.low_w or self.low_h):
            if self.low_format not in SUPPORTED_FORMATS:
                raise SourceFormatError(f"{path}: unsupported low-res VTF format {self.low_format}")
            if self.low_w <= 0 or self.low_h <= 0:
                raise SourceFormatError(f"{path}: invalid low-res thumbnail size {self.low_w}x{self.low_h}")
            low_size = _mip_size(self.low_format, self.low_w, self.low_h)
        self.depth = 1
        if minor >= 2:
            self.depth = struct.unpack_from("<H", data, 63)[0]
            if self.depth == 0:
                raise SourceFormatError(f"{path}: VTF depth cannot be 0")
        self.faces = 1
        if self.flags & TEXTUREFLAGS_ENVMAP:
            # Cubemaps carry 6 faces, or 7 (with a sphere map) in files before 7.5.
            self.faces = 6 if (minor >= 5 or self.first_frame == 0xFFFF) else 7
        high_offset = None
        if minor >= 3:
            need(data, 68, 4, path, "VTF resource count")
            num_res = struct.unpack_from("<I", data, 68)[0]
            if num_res > MAX_RESOURCES:
                raise SourceFormatError(f"{path}: too many VTF resources ({num_res})")
            need(data, 80, num_res * 8, path, "VTF resource table")
            for i in range(num_res):
                base = 80 + i * 8
                tag = bytes(data[base:base + 3])
                ofs = struct.unpack_from("<I", data, base + 4)[0]
                if tag == RSRC_HIGH_RES:
                    high_offset = ofs
                    break
        if high_offset is None:
            high_offset = header_size + low_size
        if high_offset > len(data):
            raise SourceFormatError(
                f"{path}: VTF high-res image offset {high_offset} is outside the file")
        self.high_offset = high_offset
        self._sizes = [0] * self.mip_count
        self._offsets = [0] * self.mip_count
        per = self.frames * self.faces * self.depth
        ofs = high_offset
        for level in range(self.mip_count - 1, -1, -1):
            w, h = self.mip_dims(level)
            size = _mip_size(self.format, w, h)
            self._sizes[level] = size
            self._offsets[level] = ofs
            if ofs < 0 or size * per > len(data) - ofs:
                raise SourceFormatError(
                    f"{path}: VTF image data for mip {level} is truncated or out of range "
                    f"(offset {ofs}, size {size * per}, file {len(data)} bytes)")
            ofs += size * per

    def mip_dims(self, level):
        return max(1, self.width >> level), max(1, self.height >> level)

    def pick_level(self, max_dim):
        """Smallest mip index whose larger side fits within max_dim."""
        for level in range(self.mip_count):
            w, h = self.mip_dims(level)
            if max(w, h) <= max_dim:
                return level
        return self.mip_count - 1

    def _level_offset(self, level):
        if not 0 <= level < self.mip_count:
            raise SourceFormatError(f"{self.path}: mip level {level} is outside 0..{self.mip_count - 1}")
        return self._offsets[level]

    def decode(self, level=0, frame=0, face=0, slice_index=0):
        """RGBA PIL image of one mip level, frame, face and depth slice."""
        if not isinstance(level, int) or not 0 <= level < self.mip_count:
            raise SourceFormatError(f"{self.path}: mip level {level!r} is outside 0..{self.mip_count - 1}")
        if not isinstance(frame, int) or not 0 <= frame < self.frames:
            raise SourceFormatError(f"{self.path}: frame {frame!r} is outside 0..{self.frames - 1}")
        if not isinstance(face, int) or not 0 <= face < self.faces:
            raise SourceFormatError(f"{self.path}: face {face!r} is outside 0..{self.faces - 1}")
        if not isinstance(slice_index, int) or not 0 <= slice_index < self.depth:
            raise SourceFormatError(
                f"{self.path}: slice {slice_index!r} is outside 0..{self.depth - 1}")
        w, h = self.mip_dims(level)
        size = self._sizes[level]
        index = (frame * self.faces + face) * self.depth + slice_index
        ofs = self._offsets[level] + index * size
        if ofs < 0 or ofs + size > len(self.data):
            raise SourceFormatError(f"{self.path}: VTF mip {level} image slice is truncated")
        raw = bytes(self.data[ofs:ofs + size])
        return _decode(self.format, raw, w, h, self.path)

    def decode_linear(self, level=0, frame=0, face=0, slice_index=0):
        """Float32 RGBA with linear RGB 0..1 and linear alpha 0..1."""
        arr = np.asarray(self.decode(level, frame, face, slice_index), dtype=np.float32) / 255.0
        arr[..., :3] = srgb_to_linear(arr[..., :3])
        return arr


Vtf = VtfFile


def _from_array(arr):
    return Image.fromarray(np.ascontiguousarray(arr, dtype=np.uint8), "RGBA")


def _decode(fmt, raw, w, h, path):
    expected = _mip_size(fmt, w, h)
    if len(raw) != expected:
        raise SourceFormatError(f"{path}: VTF image data has {len(raw)} bytes, expected {expected}")
    if fmt in _DXT_BLOCK:
        n = {FMT_DXT1: 1, FMT_DXT1_ONEBITALPHA: 1, FMT_DXT3: 2, FMT_DXT5: 3}[fmt]
        bw = max(4, (w + 3) // 4 * 4)
        bh = max(4, (h + 3) // 4 * 4)
        try:
            img = Image.frombytes("RGBA", (bw, bh), raw, "bcn", n)
        except (ValueError, OSError) as exc:
            raise SourceFormatError(f"{path}: bad DXT image data: {exc}") from exc
        return img.crop((0, 0, w, h)) if (bw, bh) != (w, h) else img
    buf = np.frombuffer(raw, dtype=np.uint8)

    def rgba_bytes(order):
        arr = buf.reshape(h, w, 4)
        out = np.empty((h, w, 4), dtype=np.uint8)
        for dst, src in enumerate(order):
            out[..., dst] = arr[..., src]
        return out

    if fmt == FMT_RGBA8888:
        return _from_array(buf.reshape(h, w, 4))
    if fmt == FMT_ABGR8888:
        return _from_array(rgba_bytes((3, 2, 1, 0)))
    if fmt == FMT_ARGB8888:
        return _from_array(rgba_bytes((1, 2, 3, 0)))
    if fmt == FMT_BGRA8888:
        return _from_array(rgba_bytes((2, 1, 0, 3)))
    if fmt == FMT_BGRX8888:
        out = rgba_bytes((2, 1, 0, 0))
        out[..., 3] = 255
        return _from_array(out)
    if fmt in (FMT_RGB888, FMT_BGR888, FMT_RGB888_BLUESCREEN, FMT_BGR888_BLUESCREEN):
        rgb = buf.reshape(h, w, 3)
        out = np.empty((h, w, 4), dtype=np.uint8)
        if fmt in (FMT_BGR888, FMT_BGR888_BLUESCREEN):
            out[..., 0], out[..., 1], out[..., 2] = rgb[..., 2], rgb[..., 1], rgb[..., 0]
        else:
            out[..., :3] = rgb
        out[..., 3] = 255
        if fmt in (FMT_RGB888_BLUESCREEN, FMT_BGR888_BLUESCREEN):
            blue = (out[..., 0] == 0) & (out[..., 1] == 0) & (out[..., 2] == 255)
            out[blue, 3] = 0
        return _from_array(out)
    if fmt == FMT_I8:
        grey = buf.reshape(h, w)
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[..., 0] = out[..., 1] = out[..., 2] = grey
        out[..., 3] = 255
        return _from_array(out)
    if fmt == FMT_IA88:
        out = np.empty((h, w, 4), dtype=np.uint8)
        pair = buf.reshape(h, w, 2)
        out[..., 0] = out[..., 1] = out[..., 2] = pair[..., 0]
        out[..., 3] = pair[..., 1]
        return _from_array(out)
    if fmt == FMT_A8:
        out = np.full((h, w, 4), 255, dtype=np.uint8)
        out[..., 3] = buf.reshape(h, w)
        return _from_array(out)
    if fmt in (FMT_UVWQ8888, FMT_UVLX8888):
        return _from_array(buf.reshape(h, w, 4))
    if fmt == FMT_UV88:
        uv = buf.reshape(h, w, 2)
        out = np.zeros((h, w, 4), dtype=np.uint8)
        out[..., 0] = uv[..., 0]
        out[..., 1] = uv[..., 1]
        out[..., 3] = 255
        return _from_array(out)
    if fmt == FMT_RGBA16161616:
        vals = np.frombuffer(raw, dtype="<u2").reshape(h, w, 4).astype(np.float32)
        return _from_array(np.clip(np.rint(vals * (255.0 / 65535.0)), 0, 255))
    if fmt == FMT_RGBA16161616F:
        vals = np.frombuffer(raw, dtype="<f2").reshape(h, w, 4).astype(np.float32)
        return _float_rgba(vals)
    if fmt == FMT_R32F:
        vals = np.frombuffer(raw, dtype="<f4").reshape(h, w, 1).astype(np.float32)
        return _float_rgba(vals)
    if fmt == FMT_RGB323232F:
        vals = np.frombuffer(raw, dtype="<f4").reshape(h, w, 3).astype(np.float32)
        return _float_rgba(vals)
    if fmt == FMT_RGBA32323232F:
        vals = np.frombuffer(raw, dtype="<f4").reshape(h, w, 4).astype(np.float32)
        return _float_rgba(vals)
    px = np.frombuffer(raw, dtype="<u2").reshape(h, w).astype(np.uint32)
    if fmt in (FMT_RGB565, FMT_BGR565):
        top = ((px >> 11) & 31) * 255 // 31
        mid = ((px >> 5) & 63) * 255 // 63
        low = (px & 31) * 255 // 31
        if fmt == FMT_RGB565:
            r, g, b = top, mid, low
        else:
            r, g, b = low, mid, top
        a = np.full_like(px, 255)
        return _from_channels(r, g, b, a)
    if fmt in (FMT_BGRX5551, FMT_BGRA5551):
        b = (px & 31) * 255 // 31
        g = ((px >> 5) & 31) * 255 // 31
        r = ((px >> 10) & 31) * 255 // 31
        a = np.where(px >> 15, 255, 0) if fmt == FMT_BGRA5551 else np.full_like(px, 255)
        return _from_channels(r, g, b, a)
    if fmt == FMT_BGRA4444:
        b = (px & 15) * 17
        g = ((px >> 4) & 15) * 17
        r = ((px >> 8) & 15) * 17
        a = ((px >> 12) & 15) * 17
        return _from_channels(r, g, b, a)
    raise SourceFormatError(f"{path}: unsupported VTF format {fmt}")


def _float_rgba(f):
    """Linear float colour (1, 3 or 4 channels) -> sRGB-encoded RGB, linear alpha."""
    f = np.nan_to_num(np.asarray(f, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0)
    if f.ndim == 2:
        f = f[..., None]
    if f.shape[-1] == 1:
        f = np.repeat(f, 3, axis=-1)
    rgb = linear_to_srgb(np.clip(f[..., :3], 0.0, 1.0)) * 255.0
    out = np.empty(rgb.shape[:-1] + (4,), dtype=np.uint8)
    out[..., :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    if f.shape[-1] >= 4:
        out[..., 3] = np.clip(np.rint(np.clip(f[..., 3], 0.0, 1.0) * 255.0), 0, 255).astype(np.uint8)
    else:
        out[..., 3] = 255
    return _from_array(out)


def _from_channels(r, g, b, a):
    arr = np.stack([r, g, b, a], axis=-1).astype(np.uint8)
    return _from_array(arr)
