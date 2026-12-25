"""Sound pack (.psnd) builder: Source .wav files -> mono 16-bit PCM at one sample rate.

It handles PCM (8/16-bit) and Microsoft ADPCM, which most HL2/GMod sounds use, and MP3 (TF2's voice lines)
through mpg123 if it's installed (sudo apt install mpg123).
A path can name the game it's from: "tf:sound/vo/scout_painsharp01.mp3" is looked for in TF2's files.
Layout matches psp/src/audio.c (PSN2, version 1):
  offset 0  "PSN2", version, sound count, pack rate, entries offset, data offset, 0, 0 (8 x u32)
  entries   count x {char name[24]; u32 blob offset, stored size, sample count, flags} (40 bytes)
  data      one packed (RPKX/RPKZ) or raw int16 PCM blob per sound, 16-byte aligned
Flags bit 0 loops; bits 8-11 n: stored at the pack's rate / 2^n (NPC voices, named vo_*).
The engine keeps only the small index in RAM and reads each sound when it first plays.
"""

import os
import shutil
import struct
import subprocess
import tempfile

import numpy as np

from .pakpack import pack_bytes, size_change
from .report import BuildReport, atomic_write, manifest_path, sha256_bytes
from .source.audio import (AudioFormatError, MSADPCM_ADAPT, MSADPCM_COEF, decode_msadpcm as _decode_msadpcm,
                           read_wav)
from .vpk import GameFS

PSN2_MAGIC = b"PSN2"
PSN2_VERSION = 1
PSN2_HEADER = 32
VOICE_MAX_SECONDS = 1.0
ALERT_MAX_SECONDS = 1.8  # battle cries are longer (TF2's "Incoming!")

def read_sound_list(path):
    """Lines: name  loop(0/1)  sound/path1.wav [sound/path2.wav ...]. Several paths make random variants."""
    out = []
    with open(path) as f:
        for line in f:
            line = line.split("#", 1)[0].split()
            if len(line) >= 3:
                out.append((line[0], int(line[1]), line[2:]))
    return out


def decode_wav(data):
    """Returns (mono float32 samples in -1..1, sample rate), or None if the file is unsupported/bad.

    `source.audio.read_wav` is the strict reader; this compatibility wrapper keeps the old
    None-on-failure contract used by callers and older tests."""
    try:
        return read_wav(data)
    except AudioFormatError:
        return None


def _cubic_interp(samples, x):
    """Catmull-Rom interpolation at fractional sample positions x."""
    n = len(samples)
    i1 = np.floor(x).astype(np.int64)
    t = (x - i1).astype(np.float32)
    i0 = np.clip(i1 - 1, 0, n - 1)
    i1 = np.clip(i1, 0, n - 1)
    i2 = np.clip(i1 + 1, 0, n - 1)
    i3 = np.clip(i1 + 2, 0, n - 1)
    p0, p1, p2, p3 = samples[i0], samples[i1], samples[i2], samples[i3]
    return (p1 + 0.5 * t * (p2 - p0 + t * (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3
            + t * (3.0 * (p1 - p2) + p3 - p0)))).astype(np.float32)


def _lowpass(samples, ratio):
    """Kaiser-windowed sinc low-pass at the new Nyquist before downsampling, to stop aliasing."""
    fc = 0.5 * ratio  # cycles per source sample
    taps = 47 if ratio < 0.9 else 31
    k = np.arange(taps, dtype=np.float32) - (taps - 1) / 2.0
    h = 2.0 * fc * np.sinc(2.0 * fc * k) * np.kaiser(taps, 8.6)
    h = (h / h.sum()).astype(np.float32)
    return np.convolve(samples.astype(np.float32, copy=False), h, mode="same")


def resample(samples, src_rate, dst_rate):
    if src_rate == dst_rate or len(samples) == 0:
        return samples
    ratio = dst_rate / src_rate
    s = samples.astype(np.float32, copy=False)
    if ratio < 1.0:
        s = _lowpass(s, ratio)
    n = int(len(samples) * ratio)
    if n <= 0:
        return np.zeros(0, np.float32)
    if n == 1:
        return np.array([s[0]], np.float32)
    x = np.linspace(0.0, len(s) - 1, n)
    return _cubic_interp(s, x)


def decode_mp3(data):
    """(mono float samples, rate) through mpg123, or None without it."""
    exe = shutil.which("mpg123")
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, "in.mp3"), os.path.join(d, "out.wav")
        with open(src, "wb") as f:
            f.write(data)
        if subprocess.run([exe, "-q", "-m", "-w", dst, src], capture_output=True).returncode != 0 or not os.path.exists(dst):
            return None
        with open(dst, "rb") as f:
            return decode_wav(f.read())


def build_pack(sound_list, gmod_root, out_path, rate, log=print, report=None, cache=None, preset=None):
    from .npcbuild import GAME_DIRS
    from .steam import game_dir

    fss = {"": GameFS(gmod_root)}
    cache_key = fingerprint = None
    if cache is not None:
        cache_key = f"sounds:{os.path.abspath(out_path)}:{rate}:{preset or ''}"
        parts = []
        for name, loop, paths in sound_list:
            for path in paths:
                game, _, rel = path.rpartition(":")
                if game not in fss:
                    fss[game] = GameFS(gmod_root, [game_dir(d) for d in GAME_DIRS.get(game, [])])
                data = fss[game].read(rel)
                parts.append((name, loop, path, sha256_bytes(data) if data is not None else None,
                              len(data) if data is not None else 0))
        fingerprint = cache.fingerprint([repr(parts), rate, preset or ""])
        hit = cache.should_skip(cache_key, fingerprint)
        if hit is not None:
            log(f"  cached {out_path}")
            return
    own_report = report is None
    if own_report:
        report = BuildReport("sounds", preset=preset or f"{rate}Hz", output=out_path, command="sounds")
    sounds = []
    total = 0
    no_mp3 = 0
    for name, loop, paths in sound_list:
        for vi, path in enumerate(paths):
            game, _, rel = path.rpartition(":")
            if game not in fss:
                fss[game] = GameFS(gmod_root, [game_dir(d) for d in GAME_DIRS.get(game, [])])
            data = fss[game].read(rel)
            if data is None:
                log(f"  missing {path}")
                report.skip(path, "sound file not found")
                continue
            source_hash = sha256_bytes(data)
            if rel.lower().endswith(".mp3"):
                dec = decode_mp3(data)
                if dec is None:
                    no_mp3 += 1
                    report.skip(path, "MP3 decoding needs mpg123", original_bytes=len(data), hash=source_hash)
                    continue
            else:
                dec = decode_wav(data)
            if dec is None:
                log(f"  unsupported format {path}")
                report.skip(path, "unsupported audio format", original_bytes=len(data), hash=source_hash)
                continue
            s, src_rate = dec
            # NPC voices (vo_*) are kept at a quarter of a full-rate pack's rate (half of a reduced one's)
            # and at most VOICE_MAX_SECONDS: a whole cast of them would otherwise cost megabytes
            shift = (2 if rate >= 32000 else 1) if name.startswith("vo_") else 0
            s = resample(s, src_rate, rate >> shift)
            if shift:
                s = s[: int((ALERT_MAX_SECONDS if name.endswith("_alert") else VOICE_MAX_SECONDS) * (rate >> shift))]
            s = np.nan_to_num(s, nan=0.0, posinf=1.0, neginf=-1.0)
            peak = float(np.abs(s).max()) if len(s) else 0.0
            if peak > 1.0:
                s = s / peak
            i16 = np.clip(s * 32767.0, -32768, 32767).astype("<i2")
            # Variants share a name and are told apart by index at runtime ("impact_wood" #0..n).
            sounds.append((name.encode()[:23], loop | (shift << 8), i16.tobytes(), path, len(data), source_hash,
                           name))
            total += len(i16)
    if no_mp3:
        log(f"  skipped {no_mp3} MP3 sounds: install mpg123 to include them (sudo apt install mpg123)")
    count = len(sounds)
    data_ofs = (PSN2_HEADER + count * 40 + 15) & ~15
    entries = bytearray()
    blobs = bytearray()
    ofs = data_ofs
    converted_sizes = []
    for name, flags, pcm_bytes, path, original_bytes, source_hash, sound_name in sounds:
        blob = pack_bytes(pcm_bytes)
        converted_sizes.append(len(blob))
        entries += struct.pack("<24s4I", name, ofs, len(blob), len(pcm_bytes) // 2, flags)
        blobs += blob
        pad = (-(ofs + len(blob))) & 15
        blobs += b"\0" * pad
        ofs += len(blob) + pad
    out = bytearray(data_ofs)
    struct.pack_into("<4s7I", out, 0, PSN2_MAGIC, PSN2_VERSION, count, rate, PSN2_HEADER, data_ofs, 0, 0)
    out[PSN2_HEADER : PSN2_HEADER + len(entries)] = entries
    out += blobs
    stored = len(out)
    atomic_write(out_path, bytes(out))
    raw_size = PSN2_HEADER + count * 40 + total * 2
    log(f"  wrote {out_path}: {count} sounds, {total} samples at {rate} Hz (voices lower), "
        f"{size_change(raw_size, stored)}")
    for item, converted in zip(sounds, converted_sizes):
        name, _flags, pcm_bytes, path, original_bytes, source_hash, sound_name = item
        report.add(path, original_bytes=original_bytes, converted_bytes=converted, hash=source_hash,
                   warnings=[], output=out_path, name=sound_name, samples=len(pcm_bytes) // 2)
    if own_report:
        report.write()
        report.log_summary(log)
    if cache is not None:
        cache.record(cache_key, fingerprint, [out_path, manifest_path(out_path)])
