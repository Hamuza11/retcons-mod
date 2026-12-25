"""Strict WAV reader for the sound pack builder.

Supports PCM 8/16/24/32-bit, IEEE float 32/64-bit, WAVE_FORMAT_EXTENSIBLE and
Microsoft ADPCM. Chunk sizes, format fields, coefficient tables and data blocks
are bounds checked. Bad input raises `AudioFormatError`.
"""

import struct

import numpy as np

from .errors import SourceFormatError

MSADPCM_ADAPT = [230, 230, 230, 230, 307, 409, 512, 614, 768, 614, 512, 409, 307, 230, 230, 230]
MSADPCM_COEF = [(256, 0), (512, -256), (0, 0), (192, 64), (240, 0), (460, -208), (392, -232)]
RIFF_HEADER = 12
MAX_CHANNELS = 8


class AudioFormatError(SourceFormatError):
    """A WAV file is malformed, truncated or uses an unsupported format."""


def decode_msadpcm(data, channels, block_align, coefs):
    if channels <= 0 or channels > MAX_CHANNELS:
        raise AudioFormatError(f"WAV has invalid channel count {channels}")
    if not coefs:
        raise AudioFormatError("WAV ADPCM has no predictor coefficients")
    if block_align < 7 * channels:
        raise AudioFormatError(f"WAV ADPCM block align {block_align} is too small for {channels} channels")
    out = []
    pos = 0
    while pos < len(data):
        block = data[pos : pos + block_align]
        pos += block_align
        if len(block) < 7 * channels:
            if pos - len(block) < len(data):
                raise AudioFormatError("WAV ADPCM block is truncated")
            break
        pred = list(block[0:channels])
        o = channels
        delta = [struct.unpack_from("<h", block, o + 2 * c)[0] for c in range(channels)]
        o += 2 * channels
        s1 = [struct.unpack_from("<h", block, o + 2 * c)[0] for c in range(channels)]
        o += 2 * channels
        s2 = [struct.unpack_from("<h", block, o + 2 * c)[0] for c in range(channels)]
        o += 2 * channels
        frames = [list(s2), list(s1)]
        c1 = [coefs[min(p, len(coefs) - 1)][0] for p in pred]
        c2 = [coefs[min(p, len(coefs) - 1)][1] for p in pred]
        nibbles = []
        for byte in block[o:]:
            nibbles.append(byte >> 4)
            nibbles.append(byte & 15)
        for i in range(0, len(nibbles) - channels + 1, channels):
            frame = []
            for c in range(channels):
                n = nibbles[i + c]
                sn = n - 16 if n & 8 else n
                p = (s1[c] * c1[c] + s2[c] * c2[c]) // 256 + sn * delta[c]
                p = max(-32768, min(32767, p))
                s2[c] = s1[c]
                s1[c] = p
                delta[c] = max(16, (MSADPCM_ADAPT[n] * delta[c]) // 256)
                frame.append(p)
            frames.append(frame)
        out.extend(frames)
    return (np.array(out, dtype=np.float32).reshape(-1, channels)
            if out else np.zeros((0, channels), np.float32))


def read_wav(data):
    """Decodes a WAV file to (mono float32 samples in -1..1, sample rate)."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise AudioFormatError("WAV data must be bytes")
    data = bytes(data)
    if len(data) < RIFF_HEADER:
        raise AudioFormatError("WAV header is truncated")
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AudioFormatError("not a RIFF/WAVE file")
    riff_size = struct.unpack_from("<I", data, 4)[0]
    if riff_size < 4:
        raise AudioFormatError(f"WAV RIFF size {riff_size} is too small")
    end = 8 + riff_size
    if end > len(data):
        raise AudioFormatError(f"WAV file is truncated ({len(data)} bytes, RIFF declares {end})")
    if end < RIFF_HEADER:
        raise AudioFormatError("WAV RIFF size leaves no chunks")
    pos = RIFF_HEADER
    fmt = None
    pcm = None
    while pos < end:
        if pos + 8 > end:
            raise AudioFormatError("WAV chunk header is truncated")
        cid, size = struct.unpack_from("<4sI", data, pos)
        body_start = pos + 8
        body_end = body_start + size
        if body_end > end:
            raise AudioFormatError(f"WAV chunk {cid!r} passes the end of the RIFF data")
        body = data[body_start:body_end]
        if cid == b"fmt ":
            if fmt is not None:
                raise AudioFormatError("WAV has more than one fmt chunk")
            fmt = body
        elif cid == b"data":
            if pcm is not None:
                raise AudioFormatError("WAV has more than one data chunk")
            pcm = body
        pos = body_end + (size & 1)
    if fmt is None or pcm is None:
        missing = "fmt" if fmt is None else "data"
        raise AudioFormatError(f"WAV has no {missing} chunk")
    if len(fmt) < 16:
        raise AudioFormatError(f"WAV fmt chunk is too short ({len(fmt)} bytes)")
    tag, channels, rate, _byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", fmt, 0)
    if channels == 0 or channels > MAX_CHANNELS:
        raise AudioFormatError(f"WAV has invalid channel count {channels}")
    if rate == 0:
        raise AudioFormatError("WAV sample rate is zero")
    if bits == 0:
        raise AudioFormatError("WAV bit depth is zero")
    if tag == 0xFFFE:
        if len(fmt) < 40:
            raise AudioFormatError("WAVE_FORMAT_EXTENSIBLE fmt chunk is too short")
        valid_bits = struct.unpack_from("<H", fmt, 18)[0]
        tag = struct.unpack_from("<H", fmt, 24)[0]
        if valid_bits == 0 or valid_bits > bits:
            raise AudioFormatError(f"WAVE_FORMAT_EXTENSIBLE valid bits {valid_bits} is invalid for {bits}")
    if tag == 1:
        if bits not in (8, 16, 24, 32):
            raise AudioFormatError(f"unsupported PCM bit depth {bits}")
        width = bits // 8
        expected_align = channels * width
        if block_align == 0 or block_align < expected_align:
            raise AudioFormatError(f"WAV block align {block_align} is smaller than one frame ({expected_align})")
        if bits == 16:
            n = len(pcm) // (2 * channels)
            s = np.frombuffer(pcm[: n * 2 * channels], dtype="<i2").astype(np.float32) / 32768.0
        elif bits == 8:
            n = len(pcm) // channels
            s = (np.frombuffer(pcm[: n * channels], dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif bits == 24:
            n = len(pcm) // (3 * channels)
            raw = np.frombuffer(pcm, dtype=np.uint8, count=n * 3 * channels).reshape(-1, 3)
            v = raw[:, 0].astype(np.int32) | (raw[:, 1].astype(np.int32) << 8) | (raw[:, 2].astype(np.int32) << 16)
            v = np.where(v >= 0x800000, v - 0x1000000, v)
            s = v.astype(np.float32) / 8388608.0
        else:
            n = len(pcm) // (4 * channels)
            s = (np.frombuffer(pcm, dtype="<i4", count=n * channels).astype(np.float64)
                 / 2147483648.0).astype(np.float32)
        s = s[: len(s) // channels * channels].reshape(-1, channels)
    elif tag == 2:
        coefs = MSADPCM_COEF
        if len(fmt) >= 22:
            ncoef = struct.unpack_from("<H", fmt, 20)[0]
            if ncoef == 0 or len(fmt) < 22 + 4 * ncoef:
                raise AudioFormatError(f"WAV ADPCM coefficient table is invalid ({ncoef} entries)")
            coefs = [struct.unpack_from("<hh", fmt, 22 + 4 * i)
                     for i in range(min(ncoef, len(MSADPCM_COEF)))]
        s = decode_msadpcm(pcm, channels, block_align, coefs) / 32768.0
    elif tag == 3 and bits in (32, 64):
        width = bits // 8
        if block_align == 0 or block_align < channels * width:
            raise AudioFormatError(f"WAV float block align {block_align} is too small")
        n = len(pcm) // (width * channels)
        s = np.frombuffer(pcm, dtype="<f4" if bits == 32 else "<f8", count=n * channels).astype(np.float32)
        s = np.nan_to_num(s, nan=0.0, posinf=1.0, neginf=-1.0).reshape(-1, channels)
    else:
        raise AudioFormatError(f"unsupported WAV format tag {tag} / {bits}-bit")
    return s.mean(axis=1), rate


__all__ = ["AudioFormatError", "MSADPCM_ADAPT", "MSADPCM_COEF", "decode_msadpcm", "read_wav"]
