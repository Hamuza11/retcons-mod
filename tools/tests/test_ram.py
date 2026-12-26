#!/usr/bin/env python3
"""Host tests for the PSP engine's RAM-handling code. Needs no game data or PSP SDK.

Run from the retcons-mod folder:
    python3 tools/tests/test_ram.py

Each test compiles one psp/src C file for the PC against the small stand-in headers in
tools/tests/host/stubs and runs it:
  - audio.c: PSN2 index only in RAM, PCM loaded on first play, LRU cache clear that keeps
    sounds used by active voices, and reloading after the clear.
  - ui.c: heap thumbnail slots, ui_thumbs_unload() freeing them, and reloading a thumbnail.
  - hud.c: the small static HUD canvas growing on the heap up to 32 lines, preserving old
    lines, freeing old buffers and picking the next power-of-two texture height.
  - map.c: VRAM texture packing with 16-byte padded mip levels, aligned CLUTs, sorted
    placement, exact bounds and skipping textures that do not fit.
  - collision.c: the 16-bit brush stamp counter wrapping back to 1 and clearing all stamps.
  - builder.c: grid snapping and linked-prop collection for 2.0 building.
  - builds.c: Build text files read and written at an exact path (network blueprint transfers).
When no C compiler is found the tests are skipped.
"""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(ROOT, "psp", "src")
STUBS = os.path.join(HERE, "host", "stubs")
TESTS = os.path.join(HERE, "host")


def build_and_run(cc, tmp, name, sources, extra=None):
    exe = os.path.join(tmp, name)
    cmd = [cc, "-O2", "-std=gnu11", "-Wall", "-Wextra", "-Wno-unused-parameter",
           "-Wno-unused-function", f"-I{STUBS}", f"-I{SRC}"]
    if extra:
        cmd.extend(extra)
    cmd.extend(sources)
    cmd.extend(["-o", exe, "-lm"])
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        return False, "compile failed:\n" + p.stdout + p.stderr
    p = subprocess.run([exe], capture_output=True, text=True)
    out = (p.stdout + p.stderr).strip()
    if p.returncode != 0:
        return False, f"exit {p.returncode}:\n{out}"
    return True, out


def main():
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        print("RAM host tests: skipped (no C compiler)")
        return 0
    tests = [
        ("audio cache clear", [os.path.join(TESTS, "test_audio_cache.c")], None),
        ("thumbnail unload/reload", [os.path.join(TESTS, "test_ui_thumbs.c")], None),
        ("HUD canvas growth", [os.path.join(TESTS, "test_hud_canvas.c")], None),
        ("VRAM texture packing", [os.path.join(TESTS, "test_vram_pack.c")],
         ["-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections"]),
        ("brush stamp wrap", [os.path.join(TESTS, "test_brush_wrap.c"), os.path.join(SRC, "collision.c")], None),
        ("builder snap and blueprints", [os.path.join(TESTS, "test_builder.c"), os.path.join(SRC, "builder.c")], None),
        ("build temp path", [os.path.join(TESTS, "test_build_path.c"), os.path.join(SRC, "builds.c")],
         ["-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections"]),
    ]
    failures = 0
    with tempfile.TemporaryDirectory(prefix="retcons-ram-test-") as tmp:
        for name, sources, extra in tests:
            ok, out = build_and_run(cc, tmp, "test_" + name.replace(" ", "_").replace("/", "_"), sources, extra)
            if ok:
                print(out)
            else:
                failures += 1
                print(f"FAIL  {name}: {out}")
    if failures:
        print(f"{failures} RAM host test(s) failed")
        return 1
    print("All RAM host tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
