#!/usr/bin/env python3
"""Tests for the view-model contact-sheet preview (software rasterizer, poses, placeholders).

Run from the retcons-mod folder:
    python3 tools/tests/test_preview.py
"""

import os
import struct
import sys
import tempfile

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from bspconv import preview, viewmodels  # noqa: E402
from bspconv.models import ModelMesh, StudioModel  # noqa: E402
from studio_fixtures import (  # noqa: E402
    MemoryFS,
    add_fixture,
    arm_bone_table,
    arms_parts,
    check,
    weapon_parts,
)


def _fixture_fs():
    fs = MemoryFS()
    arm_bones, arm_idx = arm_bone_table()
    arms_path = add_fixture(fs, "preview_arms", arms_parts(arm_bones, arm_idx),
                            version=44, bones=arm_bones)
    w_bones, w_idx = arm_bone_table(include_fingers=False)
    weapon_path = add_fixture(fs, "preview_weapon",
                              weapon_parts(w_idx["weapon_root"], n0=8, resolutions=(8,)),
                              version=44, bones=w_bones)
    return fs, weapon_path, arms_path


def _add_sequences(mdl, sequences=None):
    """Appends four tiny studio sequences (idle/draw/fire/reload) to a fixture MDL."""
    if sequences is None:
        sequences = [("idle", "ACT_VM_IDLE"), ("draw", "ACT_VM_DRAW"),
                     ("fire", "ACT_VM_PRIMARYATTACK"), ("reload", "ACT_VM_RELOAD")]
    out = bytearray(mdl)
    while len(out) % 4:
        out.append(0)
    anim_ofs = len(out)
    out.extend(b"\0" * 100)  # mstudioanimdesc_t
    struct.pack_into("<f", out, anim_ofs + 8, 30.0)
    struct.pack_into("<4i", out, anim_ofs + 12, 0, 2, 0, 0)  # flags, frames, moves, move index
    struct.pack_into("<2i", out, anim_ofs + 52, 0, 100)  # inline block, stream at desc + 100
    struct.pack_into("<2i", out, anim_ofs + 80, 0, 0)  # no sections
    out.extend(struct.pack("<BBh", 0, 0, 0))  # one bone stream record, default pose, last record
    while len(out) % 4:
        out.append(0)
    seq_ofs = len(out)
    out.extend(b"\0" * (212 * len(sequences)))
    for i, (label, activity) in enumerate(sequences):
        o = seq_ofs + i * 212
        label_abs = len(out)
        out.extend(label.encode("latin-1") + b"\0")
        act_abs = len(out)
        out.extend(activity.encode("latin-1") + b"\0")
        arr_abs = len(out)
        out.extend(struct.pack("<h", 0))
        struct.pack_into("<i", out, o + 4, label_abs - o)
        struct.pack_into("<i", out, o + 8, act_abs - o)
        struct.pack_into("<i", out, o + 60, arr_abs - o)
        struct.pack_into("<2i", out, o + 68, 1, 1)
        struct.pack_into("<2i", out, o + 76, 0, 0)
    struct.pack_into("<2i", out, 180, 1, anim_ofs)  # num_anims, anim_index
    struct.pack_into("<2i", out, 188, len(sequences), seq_ofs)  # num_seqs, seq_index
    return bytes(out)


def _shifted_model(model, dx=0.35):
    out = StudioModel(model.name)
    for mesh in model.meshes:
        nm = ModelMesh(mesh.material)
        nm.verts = [(v[0], v[1], v[2], v[3], v[4], v[5] + dx, v[6], v[7]) for v in mesh.verts]
        nm.tris = list(mesh.tris)
        out.meshes.append(nm)
    out.tris = sum(len(m.tris) for m in out.meshes)
    return out


def _non_background_pixels(img):
    arr = np.asarray(img.convert("RGB"), dtype=np.int16)
    bg = np.asarray(preview.BACKGROUND, dtype=np.int16)
    return int(np.any(np.abs(arr - bg) > 2, axis=2).sum())


def test_rasterizer_renders_distinct_posed_frames():
    fs, weapon_path, arms_path = _fixture_fs()
    vm = viewmodels.load_viewmodel(fs, weapon_path, arms_path, 640)
    check(vm is not None and vm.meshes, "posed view model loads")
    img = preview.render_frame(vm, 128)
    check(isinstance(img, Image.Image) and img.size == (128, 128), "render_frame returns a tile")
    check(_non_background_pixels(img) > 100, "converted mesh draws visible pixels")

    shifted = _shifted_model(vm, dx=0.35)
    out = os.path.join(tempfile.mkdtemp(prefix="preview_"), "sheet.png")
    meta = preview.render_contact_sheet(
        [{"model": vm, "label": "base"}, {"model": shifted, "label": "shifted"},
         {"placeholder": True, "label": "missing", "reason": "missing animation"}],
        out, size=96, cols=3)
    check(os.path.isfile(out), "contact sheet PNG is written")
    check(meta["width"] == 288 and meta["height"] == 96, "sheet grid size")
    check(meta["labels"] == ["base", "shifted", "missing"], "sheet labels")
    check(meta["placeholders"] == [False, False, True], "placeholder flags")
    sheet = Image.open(out)
    check(sheet.size == (288, 96), "PNG dimensions match metadata")
    t0 = np.asarray(sheet.crop((0, 0, 96, 96)), dtype=np.int16)
    t1 = np.asarray(sheet.crop((96, 0, 192, 96)), dtype=np.int16)
    t2 = np.asarray(sheet.crop((192, 0, 288, 96)), dtype=np.int16)
    check(np.abs(t0 - t1).sum() > 0, "shared-camera frames differ for different poses")
    check(np.abs(t0 - t2).sum() > 0 and np.abs(t1 - t2).sum() > 0,
          "placeholder tile differs from rendered frames")
    check(_non_background_pixels(Image.fromarray(t0.astype(np.uint8))) > 100,
          "first sheet tile has visible geometry")
    check(_non_background_pixels(Image.fromarray(t2.astype(np.uint8))) > 100,
          "placeholder tile has visible marker and label")

    # Material colour overrides change the rendered pixels (stable fallback palette otherwise).
    red = preview.render_frame(vm, 96, materials={"arms/skin": (255, 0, 0)})
    plain = preview.render_frame(vm, 96)
    check(np.abs(np.asarray(red, np.int16) - np.asarray(plain, np.int16)).sum() > 0,
          "material colour override reaches the rasterizer")


def test_preview_viewmodel_placeholders_for_missing_actions():
    fs, weapon_path, arms_path = _fixture_fs()
    out = os.path.join(tempfile.mkdtemp(prefix="preview_"), "missing.png")
    meta = preview.preview_viewmodel(fs, weapon_path, arms_path, out, tier="low", size=128,
                                     log=None)
    labels = ["idle", "draw", "fire", "reload"]
    check(meta["path"] == out and os.path.isfile(out), "preview writes the contact sheet")
    check(meta["labels"] == labels, "preview has the four pose labels")
    check(meta["missing"] == labels, "fixture MDL has no sequences, so all actions are missing")
    check(meta["present"] == [], "no pose is reported present")
    check(meta["placeholders"] == [True] * 4, "all missing frames are placeholders")
    check(meta["triangles"] > 0 and meta["frame_triangles"] == {k: 0 for k in labels},
          "converted triangles are reported and missing frames have none")
    check(meta["weapon_lod"] is not None and meta["arms_lod"] is not None, "LODs reported")
    check(isinstance(meta["hand_profile"], list) and len(meta["hand_profile"]) == 2,
          "hand profile reported")
    check(all(p["hand_tris"] > 0 for p in meta["hand_profile"]), "both hands exist in the loaded model")
    sheet = Image.open(out)
    check(sheet.size == (512, 128), "four-panel sheet size")
    arr = np.asarray(sheet.convert("RGB"))
    check(np.unique(arr.reshape(-1, 3), axis=0).shape[0] > 4, "placeholder sheet has visible labels")
    try:
        preview.preview_viewmodel(fs, weapon_path, arms_path, out, tier="ultra", log=None)
        raise AssertionError("unknown tier should fail")
    except ValueError:
        pass


def test_preview_viewmodel_renders_real_action_sequences():
    fs, weapon_path, arms_path = _fixture_fs()
    fs.files[weapon_path] = _add_sequences(fs.files[weapon_path])
    out = os.path.join(tempfile.mkdtemp(prefix="preview_"), "animated.png")
    meta = preview.preview_viewmodel(fs, weapon_path, arms_path, out, tier="high", size=112,
                                     log=None)
    labels = ["idle", "draw", "fire", "reload"]
    check(meta["labels"] == labels, "four pose labels")
    check(meta["present"] == labels and meta["missing"] == [],
          f"all four studio actions are found: present={meta['present']} missing={meta['missing']}")
    check(meta["placeholders"] == [False] * 4, "action frames are rendered, not placeholders")
    check(all(meta["frame_triangles"][k] > 0 for k in labels),
          "every rendered pose has converted geometry")
    check(meta["weapon_lod"] == 0, "high tier uses LOD 0")
    sheet = Image.open(out)
    check(sheet.size == (448, 112), "four 112px tiles")
    tiles = [np.asarray(sheet.crop((i * 112, 0, (i + 1) * 112, 112)), np.int16)
             for i in range(4)]
    check(all(_non_background_pixels(Image.fromarray(t.astype(np.uint8))) > 50 for t in tiles),
          "all four action tiles contain rendered geometry")
    check(all(np.abs(tiles[i] - tiles[0]).sum() > 0 for i in (1, 2, 3)),
          "action tiles carry their own pose labels")


def main():
    tests = [
        test_rasterizer_renders_distinct_posed_frames,
        test_preview_viewmodel_placeholders_for_missing_actions,
        test_preview_viewmodel_renders_real_action_sequences,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} preview tests passed")


if __name__ == "__main__":
    main()
