#!/usr/bin/env python3
"""Reader tests for the strict Source MDL/VVD/VTX readers and strict LOD fallback."""

import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from bspconv import models  # noqa: E402
from bspconv.source.studio import (  # noqa: E402
    SourceFormatError,
    read_mdl,
    read_vtx,
    read_vvd,
)
from studio_fixtures import (  # noqa: E402
    MemoryFS,
    add_fixture,
    box_mesh,
    check,
    part,
    quad_strip_mesh,
    used_vertex_ids,
)

BOX = (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5)


def expect_error(fn, label, text=None):
    try:
        fn()
    except SourceFormatError as exc:
        if text is not None:
            check(text.lower() in str(exc).lower(), f"{label}: unexpected message: {exc}")
        return exc
    raise AssertionError(f"{label}: expected SourceFormatError")


def simple_parts(resolutions=(4, 2, 1), materials=("props/box",), bone=0):
    return [part("body", [box_mesh(materials[0], BOX, 4, list(resolutions), bone=bone)])]


def test_mdl_versions():
    fs = MemoryFS()
    for version in (44, 48, 49):
        layout = "mdl49" if version == 49 else "classic"
        path = add_fixture(fs, f"mdl_{version}", simple_parts(), version=version, layout=layout)
        mdl = read_mdl(fs.read(path), path)
        check(mdl.version == version, f"MDL v{version} version")
        check(len(mdl.bones) == 1, f"MDL v{version} bone table")
        check(len(mdl.bodyparts) == 1 and len(mdl.bodyparts[0].models) == 1,
              f"MDL v{version} body part and model tables")
        mesh = mdl.bodyparts[0].models[0].meshes[0]
        check(mesh.num_vertices == len(box_mesh("x", BOX, 4, [4])["verts"]), "mesh count")
        check(mdl.texture_name(mesh) == "props/box", "mesh texture name")
        check(mdl.surfaceprop == "metal", "surface property")


def test_mdl_errors():
    fs = MemoryFS()
    path = add_fixture(fs, "mdl_bad", simple_parts(), version=44)
    mdl = bytearray(fs.read(path))
    expect_error(lambda: read_mdl(b"XXXX" + bytes(mdl[4:]), "bad_magic.mdl"), "bad magic", "IDST")
    expect_error(lambda: read_mdl(bytes(mdl[:200]), "short.mdl"), "truncated MDL", "out of range")
    bad_ver = bytearray(mdl)
    struct.pack_into("<i", bad_ver, 4, 43)
    expect_error(lambda: read_mdl(bytes(bad_ver), "old.mdl"), "unsupported version", "unsupported MDL version")
    bad_bp = bytearray(mdl)
    struct.pack_into("<i", bad_bp, 236, len(mdl) + 100)
    expect_error(lambda: read_mdl(bytes(bad_bp), "bad_bp.mdl"), "bad body part offset", "out of range")
    bad_tex = bytearray(mdl)
    tex_ofs = struct.unpack_from("<i", bad_tex, 208)[0]
    struct.pack_into("<i", bad_tex, tex_ofs, len(mdl) + 100)
    expect_error(lambda: read_mdl(bytes(bad_tex), "bad_tex.mdl"), "bad texture string offset", "out of range")
    bad_parent = bytearray(mdl)
    bone_ofs = struct.unpack_from("<i", bad_parent, 160)[0]
    struct.pack_into("<i", bad_parent, bone_ofs + 4, 5)  # bone 0 cannot have parent 5
    expect_error(lambda: read_mdl(bytes(bad_parent), "bad_parent.mdl"), "bad bone parent", "parent")


def test_vvd_fixups_and_layout():
    fs = MemoryFS()
    parts = [part("body", [box_mesh("props/a", BOX, 4, [4, 2, 1])])]
    path = add_fixture(fs, "vvd_fix", parts, version=44, use_fixups=True)
    mdl = read_mdl(fs.read(path), path)
    vvd = read_vvd(fs.read(path[:-4] + ".vvd"), path[:-4] + ".vvd", checksum=mdl.checksum,
                   num_bones=len(mdl.bones))
    check(vvd.version == 4 and vvd.num_lods == 3, "VVD header")
    check(len(vvd.fixups) == 4 and vvd.fixups[-1].lod == -1, "negative-LOD decoy is read but ignored")
    check([f.lod for f in vvd.fixups[:3]] == [2, 1, 0], "fixup records run coarsest LOD to LOD 0")
    # Each record holds only the vertices added at that LOD; their counts sum to the mesh size.
    check([f.num_vertices for f in vvd.fixups[:3]] == [24, 30, 96], "per-LOD new vertex counts")
    mesh = parts[0]["models"][0]["meshes"][0]
    counts = [len(used_vertex_ids(mesh, lod)) for lod in range(3)]
    check(counts == [150, 54, 24], f"fixture LOD sizes differ: {counts}")
    check(vvd.fixups[2].num_vertices < len(mesh["verts"]),
          "LOD 0 record holds only fine-only vertices, not the whole mesh")
    # Root LOD 0 gathers all records, LOD 1 drops LOD 0's new vertices, LOD 2 keeps only the coarsest.
    totals = counts
    for root, want in enumerate(totals):
        layout = vvd.layout_for_lod(mdl, root)
        check(len(layout.order) == want, f"root LOD {root} layout has {len(layout.order)} vertices, expected {want}")
        check(layout.ranges[(0, 0, 0)] == (0, want), f"root LOD {root} mesh range")
        v = vvd.vertex(layout, (0, 0, 0), want - 1)
        check(all(-0.5 - 1e-6 <= x <= 0.5 + 1e-6 for x in v.pos), "LOD vertex is from this mesh")
    expect_error(lambda: vvd.layout_for_lod(mdl, 3), "LOD outside VVD", "outside")
    expect_error(lambda: vvd.vertex(vvd.layout_for_lod(mdl, 0), (0, 0, 0), totals[0]), "vertex out of range", "vertex id")
    expect_error(lambda: read_vvd(fs.read(path[:-4] + ".vvd"), checksum=123), "VVD checksum", "checksum")
    raw = bytearray(fs.read(path[:-4] + ".vvd"))
    struct.pack_into("<i", raw, 4, 3)
    expect_error(lambda: read_vvd(bytes(raw)), "VVD version", "version")
    raw = bytearray(fs.read(path[:-4] + ".vvd"))
    vstart = struct.unpack_from("<i", raw, 56)[0]
    struct.pack_into("<f", raw, vstart + 28, float("nan"))
    expect_error(lambda: read_vvd(bytes(raw)), "non-finite vertex", "non-finite")
    raw = bytearray(fs.read(path[:-4] + ".vvd"))
    fix_start = struct.unpack_from("<i", raw, 52)[0]
    struct.pack_into("<i", raw, fix_start + 4, 999999)
    expect_error(lambda: read_vvd(bytes(raw)), "VVD fixup bounds", "outside")
    # Swapping the first two records breaks the per-mesh descending LOD order.
    raw = bytearray(fs.read(path[:-4] + ".vvd"))
    rec0 = bytes(raw[fix_start:fix_start + 12])
    rec1 = bytes(raw[fix_start + 12:fix_start + 24])
    raw[fix_start:fix_start + 12] = rec1
    raw[fix_start + 12:fix_start + 24] = rec0
    mdl2 = read_mdl(fs.read(path), path)
    vvd2 = read_vvd(bytes(raw), checksum=mdl2.checksum, num_bones=len(mdl2.bones))
    expect_error(lambda: vvd2.layout_for_lod(mdl2, 0), "unsorted fixup LODs", "descending")
    # A fixup table that ends before the records cover the mesh is rejected.
    raw = bytearray(fs.read(path[:-4] + ".vvd"))
    struct.pack_into("<i", raw, 48, 2)  # only LOD 2 and LOD 1 records remain
    vvd3 = read_vvd(bytes(raw), checksum=mdl2.checksum, num_bones=len(mdl2.bones))
    expect_error(lambda: vvd3.layout_for_lod(mdl2, 0), "short fixup table", "cover")


def test_vvd_fixups_across_models():
    fs = MemoryFS()
    left = box_mesh("props/left", (-2.0, -1.0, 0.0, -1.0, 0.0, 1.0), 4, [4, 2], bone=0)
    right = box_mesh("props/right", (1.0, 0.0, 0.0, 2.0, 1.0, 1.0), 4, [4, 2], bone=1)
    parts = [part("left_part", [left]), part("right_part", [right])]
    path = add_fixture(fs, "vvd_two_models", parts, version=44, use_fixups=True)
    mdl = read_mdl(fs.read(path), path)
    vvd = read_vvd(fs.read(path[:-4] + ".vvd"), checksum=mdl.checksum, num_bones=len(mdl.bones))
    check(len(mdl.bodyparts) == 2, "two body parts")
    for lod in (0, 1):
        layout = vvd.layout_for_lod(mdl, lod)
        check(len(layout.ranges) == 2, "layout has both meshes")
        for key, want_bounds in (((0, 0, 0), (-2.0, 1.0)), ((1, 0, 0), (1.0, 2.0))):
            mesh = parts[key[0]]["models"][0]["meshes"][0]
            want = len(used_vertex_ids(mesh, lod))
            off, count = layout.ranges[key]
            check(count == want, f"mesh {key} root LOD {lod} gathered count {count}, expected {want}")
            for i in range(count):
                p = vvd.vertex(layout, key, i).pos
                check(want_bounds[0] - 1e-5 <= p[0] <= want_bounds[1] + 1e-5,
                      f"mesh {key} got a vertex from the other model at LOD {lod}")


def test_vtx_layouts_and_strips():
    fs = MemoryFS()
    parts = [part("prop", [box_mesh("props/box", BOX, 4, [4, 2]), quad_strip_mesh("props/glass", 2)])]
    for version, layout, sg_size in ((44, "classic", 25), (48, "classic", 25), (49, "mdl49", 33)):
        path = add_fixture(fs, f"vtx_{version}", parts, version=version, layout=layout)
        data = fs.read(path[:-4] + ".dx90.vtx")
        vtx = read_vtx(data, path, mdl_version=version, checksum=0)
        check(vtx.sg_size == sg_size, f"v{version} strip group size {vtx.sg_size}")
        check(vtx.strip_size == (35 if sg_size == 33 else 27), f"v{version} strip size")
        check(vtx.num_lods == 2, "VTX LOD count")
        lod0 = vtx.lod_meshes(0, 0, 0)
        check(len(lod0[0]) == 192, "triangle-list mesh tris")
        check(lod0[1] == [(0, 1, 2), (2, 1, 3)], "triangle strip winding")
        lod1 = vtx.lod_meshes(0, 0, 1)
        check(len(lod1[0]) == 48 and lod1[1] == [(0, 1, 2), (2, 1, 3)], "LOD 1 meshes")
    # Layout detection works when the MDL version and actual VTX header width disagree.
    classic_path = add_fixture(fs, "vtx_49_classic", parts, version=49, layout="classic")
    vtx = read_vtx(fs.read(classic_path[:-4] + ".dx90.vtx"), mdl_version=49)
    check(vtx.sg_size == 25, "v49 model with classic 25-byte headers is detected")
    wide_path = add_fixture(fs, "vtx_44_wide", parts, version=44, layout="mdl49")
    vtx = read_vtx(fs.read(wide_path[:-4] + ".dx90.vtx"), mdl_version=44)
    check(vtx.sg_size == 33, "v44 model with wide 33-byte headers is detected")
    # Degenerate connector indices in a triangle strip are skipped; real triangles remain.
    strip = quad_strip_mesh("props/strip", 1)
    strip["strip_lods"] = [[(2, [0, 1, 2, 2, 3])]]
    path = add_fixture(fs, "vtx_degenerate_connector", [part("prop", [strip])], version=44)
    vtx = read_vtx(fs.read(path[:-4] + ".dx90.vtx"), mdl_version=44)
    check(vtx.lod_meshes(0, 0, 0)[0] == [(0, 1, 2)], "degenerate strip connector skipped")
    # A triangle that uses one vertex twice is rejected.
    bad = quad_strip_mesh("props/bad", 1)
    bad["lods"] = [[(0, 0, 1), (0, 1, 2)]]
    del bad["strip_lods"]
    path = add_fixture(fs, "vtx_bad_tri", [part("prop", [bad])], version=44)
    vtx = read_vtx(fs.read(path[:-4] + ".dx90.vtx"), mdl_version=44)
    expect_error(lambda: vtx.lod_meshes(0, 0, 0), "degenerate triangle", "twice")


def test_vtx_errors():
    fs = MemoryFS()
    parts = [part("prop", [box_mesh("props/box", BOX, 4, [4])])]
    path = add_fixture(fs, "vtx_bad", parts, version=44)
    data = fs.read(path[:-4] + ".dx90.vtx")
    raw = bytearray(data)
    struct.pack_into("<i", raw, 0, 6)
    expect_error(lambda: read_vtx(bytes(raw)), "VTX version", "version")
    expect_error(lambda: read_vtx(data[:30]), "truncated VTX header", "truncated")
    expect_error(lambda: read_vtx(data[:60]), "truncated VTX tree", "out of range")
    expect_error(lambda: read_vtx(data, checksum=77), "VTX checksum", "checksum")

    def first_sg(buf):
        bp_count, bp_ofs = struct.unpack_from("<2i", buf, 28)
        num_models, model_ofs = struct.unpack_from("<2i", buf, bp_ofs)
        num_lods, lod_ofs = struct.unpack_from("<2i", buf, bp_ofs + model_ofs)
        num_meshes, mesh_ofs = struct.unpack_from("<2i", buf, bp_ofs + model_ofs + lod_ofs)
        return bp_ofs + model_ofs + lod_ofs + mesh_ofs + struct.unpack_from("<i", buf, bp_ofs + model_ofs + lod_ofs + mesh_ofs + 4)[0]

    # Index and strip content errors reject the LOD when it is read, not the whole file.
    raw = bytearray(data)
    sg = first_sg(raw)
    num_verts, vert_ofs, num_indices, index_ofs = struct.unpack_from("<4i", raw, sg)
    struct.pack_into("<H", raw, sg + index_ofs, num_verts + 5)
    vtx = read_vtx(bytes(raw), mdl_version=44)
    expect_error(lambda: vtx.lod_meshes(0, 0, 0), "index out of range", "index")
    raw = bytearray(data)
    strip_ofs = struct.unpack_from("<i", raw, sg + 20)[0]
    raw[sg + strip_ofs + 18] = 0  # invalid strip flags
    vtx = read_vtx(bytes(raw), mdl_version=44)
    expect_error(lambda: vtx.lod_meshes(0, 0, 0), "bad strip flags", "flags")
    raw = bytearray(data)
    struct.pack_into("<i", raw, sg + 8, 10 ** 7)  # index count far beyond the file
    expect_error(lambda: read_vtx(bytes(raw), mdl_version=44), "bad index count", "index count")


def test_bad_strip_lod_is_rejected_alone():
    fs = MemoryFS()
    parts = simple_parts((4, 1))
    # Coarse LOD has bad strip flags: LOD 0 must still load and be used.
    path = add_fixture(fs, "bad_strip_coarse", parts, version=44, bad_strip_lod=1)
    vtx = read_vtx(fs.read(path[:-4] + ".dx90.vtx"), path, mdl_version=44)
    check(len(vtx.lod_meshes(0, 0, 0)) == 1 and len(vtx.lod_meshes(0, 0, 0)[0]) == 192,
          "valid LOD 0 is readable next to a bad strip LOD")
    expect_error(lambda: vtx.lod_meshes(0, 0, 1), "bad coarse strip LOD", "flags")
    m = models.load_model(fs, path, 500)
    check(m is not None and m.lod == 0 and m.tris == 192,
          "LOD 1 with bad strip data is rejected and LOD 0 is used")
    # LOD 0 has bad strip flags: the valid coarse LOD is still used.
    path = add_fixture(fs, "bad_strip_fine", parts, version=44, bad_strip_lod=0)
    vtx = read_vtx(fs.read(path[:-4] + ".dx90.vtx"), path, mdl_version=44)
    check(len(vtx.lod_meshes(0, 0, 1)) == 1 and len(vtx.lod_meshes(0, 0, 1)[0]) == 12,
          "valid LOD 1 is readable when LOD 0 has bad strip data")
    expect_error(lambda: vtx.lod_meshes(0, 0, 0), "bad fine strip LOD", "flags")
    m = models.load_model(fs, path, 500)
    check(m is not None and m.lod == 1 and m.tris == 12,
          "LOD 0 with bad strip data falls back to the valid coarse LOD")


def test_strict_lod_fallback():
    fs = MemoryFS()
    parts = simple_parts((4,),)
    # LOD 0 with a corrupt index is the only LOD: the loader must report a clear error.
    path = add_fixture(fs, "only_bad", parts, version=44, corrupt_lod=0)
    expect_error(lambda: models.load_model(fs, path, 100), "all LODs bad", "no valid LOD")
    # Two LODs, coarse LOD corrupt: LOD 0 is still checked and used.
    parts2 = simple_parts((4, 1))
    path = add_fixture(fs, "coarse_bad", parts2, version=44, corrupt_lod=1)
    m = models.load_model(fs, path, 50)
    check(m is not None and m.lod == 0 and m.tris > 0, "valid LOD 0 used when LOD 1 is corrupt")


def test_render_icon_returns_none_for_bad_model():
    from bspconv import extras

    fs = MemoryFS()
    parts = simple_parts((4,),)
    path = add_fixture(fs, "bad_icon", parts, version=44, corrupt_lod=0)
    check(extras.render_icon(fs, None, path) is None,
          "a spawn icon model that fails to load gives None instead of an exception")


def test_gamefs_weapon_path_alias():
    from bspconv.vpk import GameFS

    with tempfile.TemporaryDirectory() as root:
        folder = os.path.join(root, "garrysmod", "models", "weapons", "w_models")
        os.makedirs(folder)
        with open(os.path.join(folder, "w_syringegun.mdl"), "wb") as f:
            f.write(b"tf2 weapon")
        fs = GameFS(root)
        check(fs.read("models/weapons/w_models/w_syringegun.mdl") == b"tf2 weapon",
              "TF2 w_models path is read")
        check(fs.read("models/weapons/w_syringegun.mdl") == b"tf2 weapon",
              "flat weapons path falls back to w_models")

        flat = os.path.join(root, "garrysmod", "models", "weapons")
        with open(os.path.join(flat, "w_physcannon.mdl"), "wb") as f:
            f.write(b"hl2 weapon")
        check(fs.read("models/weapons/w_models/w_physcannon.mdl") == b"hl2 weapon",
              "w_models path falls back to the flat weapons folder")


def main():
    tests = [
        test_mdl_versions,
        test_mdl_errors,
        test_vvd_fixups_and_layout,
        test_vvd_fixups_across_models,
        test_vtx_layouts_and_strips,
        test_vtx_errors,
        test_bad_strip_lod_is_rejected_alone,
        test_strict_lod_fallback,
        test_render_icon_returns_none_for_bad_model,
        test_gamefs_weapon_path_alias,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"ok  {len(tests)} source reader tests passed")


if __name__ == "__main__":
    main()
