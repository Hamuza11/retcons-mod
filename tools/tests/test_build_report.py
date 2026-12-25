#!/usr/bin/env python3
"""Tests for presets, manifests, the content-hash build cache and atomic writes.

Run from the retcons-mod folder:
    python3 tools/tests/test_build_report.py
"""

import json
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from bspconv import cache as cache_mod, config, convert, npcbuild, preview, props, report, vmbuild, workshop  # noqa: E402
from bspconv.pmap import PmapWriter  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def expect_error(fn, cls, label):
    try:
        fn()
    except cls:
        return
    raise AssertionError(f"{label}: expected {cls.__name__}")


def test_presets_and_module_tables():
    names = ["ultra-low", "low", "balanced", "high"]
    check(list(config.PRESET_ORDER) == names, "four presets in order")
    check([config.preset(n)["label"] for n in names] == ["Ultra Low", "Low", "Balanced", "High"],
          "preset labels")
    check(config.normalize_preset("ultra_low") == "ultra-low", "ultra_low alias")
    expect_error(lambda: config.normalize_preset("ultra"), ValueError, "unknown preset")
    check(config.engine_tier("ultra-low") == "low" and config.preset_suffix("ultra-low") == ".low",
          "ultra-low uses the low-detail suffix")
    check(config.engine_tier("balanced") == "high" and config.preset_suffix("balanced") == "",
          "balanced uses the full-detail suffix")
    check(config.preset_targets("both") == ["high", "low"], "legacy both targets")
    check(config.preset_targets("both", include_ps2=True) == ["high", "low", "ps2"], "npc both targets")
    check(config.preset_targets("low", include_ps2=False) == ["low"], "legacy low target")

    # Old high/low values must not change: existing engine data and tests rely on them.
    check(convert.TIERS["high"]["tex"] == 128 and convert.TIERS["low"]["tex"] == 64, "legacy map tex limits")
    check(convert.TIERS["low"]["cell"] == 2048.0 and convert.TIERS["low"]["id"] == 0, "legacy low map settings")
    check(convert.TIERS["balanced"]["id"] == 1 and convert.TIERS["balanced"]["cell"] < convert.TIERS["low"]["cell"],
          "balanced map settings sit between low and high")
    check(convert.TIERS["ultra-low"]["tex"] < convert.TIERS["low"]["tex"], "ultra-low map texture limit")
    check(props.TIERS["high"]["max_tris"] == 800 and props.TIERS["low"]["max_tris"] == 300,
          "legacy prop budgets")
    check(props.TIERS["ultra-low"]["max_tris"] < props.TIERS["low"]["max_tris"],
          "ultra-low prop budget is smaller")
    check(vmbuild.TIERS["low"]["max_tris"] == 744 and vmbuild.TIERS["low"]["weapon_tris"] == 384
          and vmbuild.TIERS["low"]["arms_tris"] == 360, "low view-model budgets preserved")
    check(vmbuild.TIERS["high"]["weapon_tris"] == 450 and vmbuild.TIERS["high"]["arms_tris"] == 350,
          "high view-model budgets preserved")
    check(vmbuild.TIERS["balanced"]["fps"] > vmbuild.TIERS["low"]["fps"]
          and vmbuild.TIERS["balanced"]["skin_tex"] >= vmbuild.TIERS["low"]["skin_tex"],
          "balanced view-model rates and skin texture override")
    check(npcbuild.TIERS["high"]["max_tris"] == 1000 and npcbuild.TIERS["low"]["max_tris"] == 450,
          "legacy NPC budgets")
    check(npcbuild.TIERS["ps2"].get("ragdolls") and not npcbuild.TIERS["low"].get("ragdolls"),
          "ps2 keeps ragdoll-only characters")
    check("ultra-low" in npcbuild.GESTURE_FPS and "balanced" in npcbuild.GESTURE_FPS,
          "gesture rates cover new presets")
    # Per-role overrides exist.
    for name in names:
        row = config.preset(name)
        for key in ("map", "prop", "viewmodel", "npc"):
            check(key in row, f"{name} has {key} settings")
        check(row["viewmodel"]["skin_tex"] >= row["viewmodel"]["tex"],
              f"{name} gives skin textures at least as much space as weapon textures")
        vm_row = row["viewmodel"]
        check(vm_row["weapon_tris"] + vm_row["arms_tris"] == vm_row["max_tris"],
              f"{name} view-model role budgets add up")
        check(preview._tier_setup(name) ==
              (vm_row["max_tris"], vm_row["root_lod"], vm_row["weapon_tris"], vm_row["arms_tris"]),
              f"preview uses {name} view-model budgets")
    check(workshop.output_plan("ultra-low") == [("ultra-low", ".low")], "workshop accepts one preset")
    check(workshop.output_plan("balanced") == [("balanced", "")], "workshop balanced writes full detail")
    check(workshop.output_plan() == [("high", ""), ("low", ".low")], "workshop default builds both tiers")


def test_manifest_and_report():
    tmp = tempfile.mkdtemp(prefix="manifest_")
    out = os.path.join(tmp, "props.ppak")
    r = report.BuildReport("props", preset="low", output=out, command="props")
    a = r.add("models/a.mdl", original_bytes=1000, converted_bytes=400, hash="abc", lod=1,
              triangles=120, warnings=["missing texture x"])
    b = r.add("models/b.mdl", original_bytes=2000, converted_bytes=500, hash="def", lod=0,
              triangles=200)
    s = r.skip("models/c.mdl", "not found", original_bytes=300, hash="ghi")
    check(a["skipped"] is False and s["skipped"] is True, "records mark skipped assets")
    summary = r.summary()
    check(summary["assets"] == 2 and summary["skipped"] == 1, "summary counts built and skipped")
    check(summary["original_bytes"] == 3000 and summary["converted_bytes"] == 900
          and summary["savings_bytes"] == 2100, "summary totals sizes")
    check(summary["skipped_original_bytes"] == 300, "skipped source bytes are separate")
    check("saved" in r.summary_line() and "skipped 1" in r.summary_line(), "summary line")
    path = r.write()
    check(path == out + ".manifest.json" and os.path.isfile(path), "manifest written beside output")
    data = report.read_manifest(path)
    check(data["schema"] == report.MANIFEST_VERSION and data["converter_version"] == config.CONVERTER_VERSION,
          "manifest header fields")
    check(data["kind"] == "props" and data["preset"] == "low", "manifest kind and preset")
    check(len(data["assets"]) == 3 and len(data["skipped"]) == 1, "manifest asset and skip lists")
    check(data["skipped"][0]["source"] == "models/c.mdl", "skipped asset recorded with source")
    check(data["assets"][0]["warnings"] == ["missing texture x"], "warnings recorded")
    check(data["assets"][0]["hash"] == "abc" and data["assets"][0]["triangles"] == 120, "hash/LOD/triangles")
    check(report.format_bytes(1536) == "1.5 KB", "byte formatting")

    # Validation rejects bad summaries and records.
    bad = json.loads(json.dumps(data))
    bad["summary"]["assets"] = "two"
    expect_error(lambda: report.validate_manifest(bad), ValueError, "bad summary")
    bad = json.loads(json.dumps(data))
    del bad["assets"][0]["converted_bytes"]
    expect_error(lambda: report.validate_manifest(bad), ValueError, "missing asset field")
    bad = json.loads(json.dumps(data))
    bad["skipped"] = []
    expect_error(lambda: report.validate_manifest(bad), ValueError, "skipped list mismatch")
    bad = json.loads(json.dumps(data))
    bad["schema"] = 99
    expect_error(lambda: report.validate_manifest(bad), ValueError, "schema mismatch")
    r2 = report.BuildReport("empty", preset="high")
    check(r2.summary()["savings_ratio"] == 0.0, "empty report has zero savings ratio")
    expect_error(lambda: r2.write(), ValueError, "manifest path required without output")


def test_atomic_write_and_pmap_validation():
    tmp = tempfile.mkdtemp(prefix="atomic_")
    path = os.path.join(tmp, "out.bin")
    report.atomic_write(path, b"old")
    report.atomic_write(path, b"new")
    check(open(path, "rb").read() == b"new", "atomic write replaces content")
    check(not [n for n in os.listdir(tmp) if n.endswith(".tmp")], "no temporary files left after success")

    # A failed write keeps the old file and removes the temporary file.
    report.atomic_write(path, b"kept")
    try:
        report.atomic_write(path, None)
        raise AssertionError("writing None should fail")
    except TypeError:
        pass
    check(open(path, "rb").read() == b"kept", "failed atomic write keeps the old file")
    check(not [n for n in os.listdir(tmp) if n.endswith(".tmp")], "failed atomic write cleans up")

    w = PmapWriter()
    w.add("INFO", b"abcd", 1)
    check(w.validate_sections(), "valid sections pass validation")
    good_out = os.path.join(tmp, "good.pmap")
    w.write(good_out)
    check(os.path.isfile(good_out), "valid writer writes output")

    for label in ("duplicate", "short id", "negative count", "empty counted"):
        def make(label=label):
            w2 = PmapWriter()
            if label == "duplicate":
                w2.add("INFO", b"abcd", 1)
                w2.add("INFO", b"efgh", 1)
            elif label == "short id":
                w2.add("BAD", b"x", 0)
            elif label == "negative count":
                w2.add("NEG!", b"x", -1)
            else:
                w2.add("EMPT", b"", 2)
            return w2
        out = os.path.join(tmp, label.replace(" ", "_") + ".pmap")
        report.atomic_write(out, b"old-output")
        expect_error(lambda make=make, out=out: make().write(out), (ValueError, AssertionError), label)
        check(open(out, "rb").read() == b"old-output", f"{label}: old output is untouched")


def test_build_cache_roundtrip():
    tmp = tempfile.mkdtemp(prefix="cache_")
    cache_path = os.path.join(tmp, ".bspconv-cache.json")
    out = os.path.join(tmp, "props.ppak")
    report.atomic_write(out, b"pack-bytes")
    c = cache_mod.BuildCache(cache_path)
    fp = c.fingerprint(["input-a", 3])
    check(c.should_skip("k", fp) is None, "no entry is never a cache hit")
    c.record("k", fp, [out], raw_size=10)
    c2 = cache_mod.BuildCache(cache_path)
    hit = c2.should_skip("k", fp)
    check(hit is not None and hit["raw_size"] == 10, "matching entry is a cache hit")
    check(c2.should_skip("k", c2.fingerprint(["input-b", 3])) is None, "changed fingerprint misses")
    check(c2.should_skip("other", fp) is None, "other key misses")

    # Changed output or missing output invalidates the entry.
    report.atomic_write(out, b"different-bytes")
    check(c2.should_skip("k", fp) is None, "changed output content invalidates cache")
    report.atomic_write(out, b"pack-bytes")
    os.remove(out)
    check(c2.should_skip("k", fp) is None, "missing output invalidates cache")
    c2.record("empty", fp, [], raw_size=4)
    check(c2.should_skip("empty", fp) is None, "entry with no outputs is not skippable")
    check(c2.fingerprint([b"abc"]) != c2.fingerprint([b"abd"]), "byte parts affect fingerprint")

    # The manifest is part of the recorded outputs: deleting it invalidates the cache entry.
    report.atomic_write(out, b"pack-bytes")
    manifest = report.manifest_path(out)
    report.atomic_write(manifest, b"{}")
    c3 = cache_mod.BuildCache(cache_path)
    c3.record("with-manifest", fp, [out, manifest], raw_size=1)
    check(c3.should_skip("with-manifest", fp) is not None, "output plus manifest is a cache hit")
    os.remove(manifest)
    check(c3.should_skip("with-manifest", fp) is None, "missing manifest invalidates the cache")

    # Model source info hashes only present files and counts their bytes.
    class FS:
        def __init__(self):
            self.files = {"m.mdl": b"mdl", "m.vvd": b"vvddata", "m.dx90.vtx": b"vtx"}

        def read(self, path):
            return self.files.get(path)

    fs = FS()
    digest, size = cache_mod.model_source_info(fs, "m.mdl")
    check(size == len(b"mdl") + len(b"vvddata") + len(b"vtx"), "model source size sums present files")
    check(digest and len(digest) == 64, "model source hash is sha256")
    fs.files["m.vvd"] = b"changed"
    digest2, size2 = cache_mod.model_source_info(fs, "m.mdl")
    check(digest2 != digest and size2 == size, "content change changes model hash")
    check(cache_mod.model_source_info(fs, "missing.mdl") == (None, 0), "missing model has no source info")

    # The converter's own source is part of the fingerprint, and outputs are stored by absolute path.
    check(len(cache_mod.converter_code_fingerprint()) == 64, "converter code fingerprint is sha256")
    rel = os.path.relpath(os.path.join(tmp, "relative.bin"), os.getcwd())
    report.atomic_write(rel, b"relative-output")
    c4 = cache_mod.BuildCache(os.path.join(tmp, "relative-cache.json"))
    fp4 = c4.fingerprint(["relative"])
    c4.record("relative", fp4, [rel])
    check(list(c4.entries["relative"]["outputs"]) == [os.path.abspath(rel)],
          "cache records absolute output paths")
    check(c4.should_skip("relative", fp4) is not None, "relative output path is still a cache hit")


def test_preview_cli_parser():
    # The preview command is wired with the shared preset choices; parse only (no gmod needed).
    from bspconv import __main__ as cli

    # main() validates gmod before running; inspect parser indirectly by calling with bad preset.
    try:
        cli.main(["preview", "models/x.mdl", "--tier", "ultra", "--gmod", "/nonexistent"])
        raise AssertionError("bad preset should fail argparse")
    except SystemExit as exc:
        check(exc.code != 0, "argparse rejects unknown preview tier")
    try:
        cli.main(["preview", "models/x.mdl", "--preset", "ultra", "--gmod", "/nonexistent"])
        raise AssertionError("bad preset should fail argparse")
    except SystemExit as exc:
        check(exc.code != 0, "argparse rejects unknown preview preset")


def main():
    tests = [
        test_presets_and_module_tables,
        test_manifest_and_report,
        test_atomic_write_and_pmap_validation,
        test_build_cache_roundtrip,
        test_preview_cli_parser,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} build report tests passed")


if __name__ == "__main__":
    main()
