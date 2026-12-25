#!/usr/bin/env python3
"""Tests for the split map pipeline: world batches, strict BSP validation and PVS checks.

Run from the retcons-mod folder:
    python3 tools/tests/test_map_pipeline.py
"""

import os
import shutil
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from bspconv import convert  # noqa: E402
from bspconv.bsp import Bsp  # noqa: E402
from bspconv.map import pvs, validate  # noqa: E402
from bspconv.map.world import Batch  # noqa: E402
from bspconv.pakpack import unpack_bytes  # noqa: E402
from bspconv.source.vtf import FMT_RGBA8888  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def expect_error(fn, cls, label, text=None):
    try:
        fn()
    except cls as exc:
        if text is not None:
            check(text.lower() in str(exc).lower(), f"{label}: unexpected message: {exc}")
        return exc
    raise AssertionError(f"{label}: expected {cls.__name__}")


def build_vmt(base="test/wall"):
    return f'"LightmappedGeneric"\n{{\n"$basetexture" "{base}"\n}}\n'.encode()


def build_vtf(width=4, height=4, rgba=(200, 40, 40, 255)):
    header = bytearray(80)
    header[0:4] = b"VTF\0"
    struct.pack_into("<3I", header, 4, 7, 2, 80)
    struct.pack_into("<HHIHH", header, 16, width, height, 0, 1, 0)
    struct.pack_into("<3f", header, 32, 1.0, 0.5, 0.25)
    struct.pack_into("<i", header, 52, FMT_RGBA8888)
    header[56] = 1  # one mip level
    struct.pack_into("<i", header, 57, -1)
    header[61] = 0
    header[62] = 0
    struct.pack_into("<H", header, 63, 1)
    return bytes(header) + bytes(rgba) * (width * height)


SOURCE_HEADER = 8 + 64 * 16 + 4
LUMP_ENTITIES, LUMP_PLANES, LUMP_TEXDATA, LUMP_VERTEXES = 0, 1, 2, 3
LUMP_VISIBILITY, LUMP_NODES, LUMP_TEXINFO, LUMP_FACES = 4, 5, 6, 7
LUMP_LIGHTING, LUMP_LEAFS = 8, 10
LUMP_EDGES, LUMP_SURFEDGES, LUMP_MODELS, LUMP_LEAFFACES = 12, 13, 14, 16
LUMP_LEAFBRUSHES, LUMP_BRUSHES, LUMP_BRUSHSIDES = 17, 18, 19
LUMP_TEXDATA_STRING_DATA, LUMP_TEXDATA_STRING_TABLE = 43, 44


def build_test_bsp(face_texinfo=0, lightofs=-1, styles=(255, 255, 255, 255), entity_model=None,
                   face_firstedge=0, face_numedges=4, face_lm_size=(0, 0), face_planenum=0,
                   lighting=b"", extra_faces=b""):
    """Builds a small valid Source BSP v20 with one square floor face and one visible cluster."""
    lumps = [b""] * 64
    versions = [0] * 64
    ents = '{\n"classname" "worldspawn"\n"skyname" ""\n}\n'
    if entity_model is not None:
        ents += '{\n"classname" "func_brush"\n"model" "%s"\n}\n' % entity_model
    lumps[LUMP_ENTITIES] = ents.encode()
    lumps[LUMP_PLANES] = struct.pack("<4fi", 0.0, 0.0, 1.0, 0.0, 0)
    vertexes = [(0.0, 0.0, 0.0), (128.0, 0.0, 0.0), (128.0, 128.0, 0.0), (0.0, 128.0, 0.0)]
    lumps[LUMP_VERTEXES] = b"".join(struct.pack("<3f", *v) for v in vertexes)
    edges = [(0, 0), (0, 1), (1, 2), (2, 3), (3, 0)]
    lumps[LUMP_EDGES] = b"".join(struct.pack("<2H", *e) for e in edges)
    lumps[LUMP_SURFEDGES] = struct.pack("<4i", 1, 2, 3, 4)
    face = struct.pack("<HBBihhhh4Bif2i2i", face_planenum, 0, 0, face_firstedge, face_numedges,
                       face_texinfo, -1, 0, *styles, lightofs, 0.0,
                       0, 0, face_lm_size[0], face_lm_size[1])
    face += struct.pack("<i", 0) + b"\0" * 8
    check(len(face) == 56, "synthetic face record size")
    lumps[LUMP_FACES] = face + extra_faces
    texinfo = struct.pack("<16f2i", 1.0 / 64.0, 0.0, 0.0, 0.0, 0.0, 1.0 / 64.0, 0.0, 0.0,
                          0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0)
    lumps[LUMP_TEXINFO] = texinfo
    lumps[LUMP_TEXDATA] = struct.pack("<3f5i", 0.5, 0.5, 0.5, 0, 4, 4, 4, 4)
    lumps[LUMP_TEXDATA_STRING_DATA] = b"test/wall\0"
    lumps[LUMP_TEXDATA_STRING_TABLE] = struct.pack("<i", 0)
    lumps[LUMP_MODELS] = struct.pack("<9f3i", 0.0, 0.0, 0.0, 128.0, 128.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 1)
    node = struct.pack("<3i6h2H", 0, -1, -2, 0, 0, 0, 128, 128, 0, 0, 1) + b"\0" * 4
    check(len(node) == 32, "synthetic node record size")
    lumps[LUMP_NODES] = node
    leaf0 = struct.pack("<ihh3h3h4H", 0, 0, 0, 0, 0, 0, 128, 128, 0, 0, 1, 0, 0) + b"\0" * 4
    leaf1 = struct.pack("<ihh3h3h4H", 0, -1, 0, 0, 0, 0, 128, 128, 0, 1, 0, 0, 0) + b"\0" * 4
    check(len(leaf0) == 32 and len(leaf1) == 32, "synthetic leaf record size")
    lumps[LUMP_LEAFS] = leaf0 + leaf1
    versions[LUMP_LEAFS] = 1
    lumps[LUMP_LEAFFACES] = struct.pack("<H", 0)
    lumps[LUMP_VISIBILITY] = struct.pack("<iii", 1, 12, 0) + b"\x01"
    lumps[LUMP_LIGHTING] = lighting

    out = bytearray(SOURCE_HEADER)
    struct.pack_into("<4si", out, 0, b"VBSP", 20)
    for i, data in enumerate(lumps):
        if not data:
            struct.pack_into("<iii4s", out, 8 + i * 16, 0, 0, versions[i], b"\0\0\0\0")
            continue
        out += b"\0" * ((-len(out)) % 16)
        ofs = len(out)
        out += data
        struct.pack_into("<iii4s", out, 8 + i * 16, ofs, len(data), versions[i], b"\0\0\0\0")
    struct.pack_into("<i", out, 8 + 64 * 16, 0)
    return bytes(out)


def test_pvs_row_coding_and_verification():
    # Rows with 0x00 and 0xFF runs, repeated rows and a partial tail round trip.
    rows = [
        bytes([0, 0, 0, 0, 1, 255, 255, 0]),
        bytes([0, 0, 0, 0, 1, 255, 255, 0]),
        bytes([2, 3, 4, 0, 0, 0, 0, 0]),
        bytes([255] * 8),
    ]
    raw = b"".join(rows)
    for row_bytes, count in ((8, 4), (8, 0)):
        data = raw if count else b""
        coded = pvs.code_rows(data, row_bytes, count)
        check(pvs.decode_rows(coded, row_bytes, count) == data, f"{count} coded rows round trip")
    coded = pvs.code_rows(raw, 8, 4)
    check(len(coded) < len(raw) + 16, "coding stores repeated rows once")
    check(pvs.decode_rows(coded, 0, 4) == b"", "zero-width rows decode to empty")

    expect_error(lambda: pvs.decode_rows(coded[:8], 8, 4), ValueError, "truncated table", "truncated")
    expect_error(lambda: pvs.decode_rows(coded[:-1], 8, 4), ValueError, "truncated row", "truncated")
    bad = struct.pack("<I", 4) + bytes([0, 0]) + b"\0" * 8
    expect_error(lambda: pvs.decode_rows(bad, 8, 1), ValueError, "zero run", "zero-length")
    bad = struct.pack("<I", 4) + bytes([5, 0, 9]) + b"\0" * 8
    expect_error(lambda: pvs.decode_rows(bad, 8, 1), ValueError, "run past row", "row end")
    bad = struct.pack("<I", 999) + b"\0" * 8
    expect_error(lambda: pvs.decode_rows(bad, 8, 1), ValueError, "bad offset", "offset")

    # Spatial PVS bit map groups a cell's materials at neighbouring bits.
    batches = []
    for mat in range(3):
        for cell in ((0, 0, 0), (1, 0, 0), (0, 1, 0)):
            b = Batch(mat)
            b.cell = cell
            batches.append(b)
    pvs_bit = pvs.spatial_pvs_map(batches)
    check(sorted(pvs_bit) == list(range(len(batches))), "PVSM is a permutation")
    check(sorted(pvs_bit[mat * 3] for mat in range(3)) == [0, 1, 2],
          "materials of the same cell share PVS bits")

    # Coded rows decode through PVSM to the exact expected visible batch sets.
    row_words = (len(batches) + 31) // 32
    raw_rows = bytearray()
    expected = []
    for c in range(len(batches)):
        visible = {c} if c < 2 else {0, 4}
        row = [0] * row_words
        for bi in visible:
            bit = pvs_bit[bi]
            row[bit >> 5] |= 1 << (bit & 31)
        raw_rows += struct.pack(f"<{row_words}I", *row)
        expected.append(visible)
    coded = pvs.code_rows(bytes(raw_rows), row_words * 4, len(expected))
    check(pvs.verify_pvs_rows(coded, row_words * 4, len(expected), pvs_bit, expected),
          "matching rows verify")
    expect_error(lambda: pvs.verify_pvs_rows(coded, row_words * 4, len(expected), pvs_bit,
                                             expected[:-1] + [{0}]),
                 ValueError, "visible set mismatch", "mismatch")
    expect_error(lambda: pvs.verify_pvs_rows(coded, row_words * 4, len(expected),
                                             [0] * len(batches), expected),
                 ValueError, "bad PVSM", "permutation")
    bad_rows = bytearray(raw_rows)
    bad_rows[3] |= 0x80  # bit 31 is outside the batch count
    bad_coded = pvs.code_rows(bytes(bad_rows), row_words * 4, len(expected))
    expect_error(lambda: pvs.verify_pvs_rows(bad_coded, row_words * 4, len(expected), pvs_bit, expected),
                 ValueError, "out of range bit", "out-of-range")


def test_pvs_build_empty_and_failure():
    class FakeBsp:
        def __init__(self, visibility):
            self.visibility = visibility

        def num_clusters(self):
            return len(self.visibility)

        def cluster_pvs(self, c):
            return self.visibility[c]

    bsp = FakeBsp([{0, 1}, {1}, set()])
    batches = []
    for i, clusters in enumerate(({0}, {0, 1}, {1}, set())):
        b = Batch(0)
        b.cell = (i, 0, 0)
        b.clusters = clusters
        batches.append(b)
    pvs_bit = pvs.spatial_pvs_map(batches)
    result = pvs.build_pvs(bsp, batches, pvs_bit)
    check(result.num_clusters == 3 and result.row_bytes == 4 and result.row_words == 1,
          "PVS row shape")
    check(result.expected == [{0, 1, 2}, {1, 2}, set()], f"independent expected visibility: {result.expected}")
    check(pvs.verify_pvs_rows(result.coded, result.row_bytes, result.num_clusters, pvs_bit, result.expected),
          "built PVS rows verify")
    # A tampered row must fail verification.
    bad = pvs.code_rows(bytes(4 + 4 + 4 + 4), 4, 3)
    expect_error(lambda: pvs.verify_pvs_rows(bad, 4, 3, pvs_bit, result.expected),
                 ValueError, "tampered PVS", "mismatch")

    # Zero clusters and zero batches keep empty PVS data.
    empty = pvs.build_pvs(FakeBsp([]), [], [])
    check(empty.data == b"" and empty.coded == b"" and empty.num_clusters == 0 and empty.expected == [],
          "zero-cluster PVS is empty")
    check(pvs.verify_pvs_rows(empty.coded, 0, 0, [], []), "zero-cluster PVS verifies")
    no_batches = pvs.build_pvs(FakeBsp([set(), set()]), [], [])
    check(no_batches.data == b"" and no_batches.row_words == 0 and no_batches.expected == [set(), set()],
          "clusters with no batches produce empty rows")
    check(pvs.verify_pvs_rows(no_batches.coded, 0, 2, [], no_batches.expected),
          "clusters without batches verify")


def test_bsp_validation_accepts_valid_and_rejects_damage():
    raw = build_test_bsp()
    path = "<memory>"
    validate.validate_source_bytes(raw, path)
    # Parse a real Bsp from a temporary file because Bsp.__init__ opens a path.
    tmp = tempfile.mkdtemp(prefix="maptest_")
    try:
        good_path = os.path.join(tmp, "good.bsp")
        with open(good_path, "wb") as f:
            f.write(raw)
        bsp = Bsp(good_path)
        check(validate.validate_bsp(bsp, good_path), "valid synthetic BSP passes validation")
        check(convert.open_bsp(good_path).version == 20, "open_bsp returns the validated BSP")

        # Truncated header/lump and missing header bytes.
        expect_error(lambda: validate.validate_source_bytes(raw[:20], path), ValueError,
                     "short header", "truncated")
        expect_error(lambda: validate.validate_source_bytes(raw[:-3], path), ValueError,
                     "truncated lump data", "outside the file")
        expect_error(lambda: validate.validate_source_bytes(b"XXXX" + raw[4:], path), ValueError,
                     "bad magic", "not a Source BSP")
        bad_raw = bytearray(raw)
        struct.pack_into("<i", bad_raw, 4, 18)
        expect_error(lambda: validate.validate_source_bytes(bytes(bad_raw), path), ValueError,
                     "old version", "unsupported")

        # Bad face texinfo index.
        bad = os.path.join(tmp, "bad_face.bsp")
        with open(bad, "wb") as f:
            f.write(build_test_bsp(face_texinfo=99))
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "texinfo index")
        check_fails(lambda: convert.open_bsp(bad), "texinfo index")

        # Bad edge range and bad face plane index.
        with open(bad, "wb") as f:
            f.write(build_test_bsp(face_firstedge=9))
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "edge range")
        with open(bad, "wb") as f:
            f.write(build_test_bsp(face_planenum=3))
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "plane index")

        # Lightmap offset outside the lighting lump.
        with open(bad, "wb") as f:
            f.write(build_test_bsp(lightofs=4, styles=(0, 255, 255, 255), face_lm_size=(4, 4)))
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "lightmap range")
        # A valid lightmap offset inside a 4x4 lightmap passes.
        light = b"\x10\x20\x30\x00" * 25
        with open(bad, "wb") as f:
            f.write(build_test_bsp(lightofs=0, styles=(0, 255, 255, 255), face_lm_size=(4, 4), lighting=light))
        check(validate.validate_bsp(Bsp(bad), bad), "valid lightmap passes")

        # Entity brush model index outside the model table, and an invalid model string.
        with open(bad, "wb") as f:
            f.write(build_test_bsp(entity_model="*7"))
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "entity model index")
        with open(bad, "wb") as f:
            f.write(build_test_bsp(entity_model="*x"))
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "invalid entity model string")

        # Bad leaf cluster and bad visibility offset.
        tr = bytearray(build_test_bsp())
        leaf_ofs = struct.unpack_from("<i", tr, 8 + LUMP_LEAFS * 16)[0]
        struct.pack_into("<h", tr, leaf_ofs + 4, 5)
        with open(bad, "wb") as f:
            f.write(tr)
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "leaf cluster")
        av = bytearray(build_test_bsp())
        voff = struct.unpack_from("<i", av, 8 + LUMP_VISIBILITY * 16)[0]
        struct.pack_into("<i", av, voff + 4, 999)
        with open(bad, "wb") as f:
            f.write(av)
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "visibility offset")

        # Truncated faces lump (record size mismatch).
        tf = bytearray(build_test_bsp())
        _fofs, flen = struct.unpack_from("<ii", tf, 8 + LUMP_FACES * 16)
        struct.pack_into("<i", tf, 8 + LUMP_FACES * 16 + 4, flen - 3)
        with open(bad, "wb") as f:
            f.write(tf)
        check_fails(lambda: validate.validate_bsp(Bsp(bad), bad), "faces lump size")

        # End-to-end convert_map on the synthetic map, with loose VMT/VTF files.
        gmod = os.path.join(tmp, "gmod")
        os.makedirs(os.path.join(gmod, "garrysmod", "materials", "test"))
        os.makedirs(os.path.join(tmp, "maps"))
        with open(os.path.join(gmod, "garrysmod", "materials", "test", "wall.vmt"), "wb") as f:
            f.write(build_vmt())
        with open(os.path.join(gmod, "garrysmod", "materials", "test", "wall.vtf"), "wb") as f:
            f.write(build_vtf())
        map_path = os.path.join(tmp, "maps", "test.bsp")
        with open(map_path, "wb") as f:
            f.write(build_test_bsp())
        out_path = os.path.join(tmp, "test.pmap")
        logs = []
        size = convert.convert_map(map_path, gmod, out_path, "low", log=logs.append)
        check(size > 0 and os.path.isfile(out_path), "convert_map wrote a pmap")
        check(any("PVS check" in line and "match source visibility" in line for line in logs),
              "convert_map logs the PVS check")
        data = unpack_bytes(open(out_path, "rb").read())
        check(data[:4] == b"PMAP" and struct.unpack_from("<I", data, 4)[0] == 7, "PMAP v7 header")
        count = struct.unpack_from("<I", data, 8)[0]
        sections = {}
        for i in range(count):
            sid, ofs, length, cnt = struct.unpack_from("<4sIII", data, 16 + i * 16)
            sections[sid] = (ofs, length, cnt)
        check(b"PVSZ" in sections and b"PVSM" in sections and b"TEXS" in sections,
              "PMAP has PVSZ, PVSM and TEXS sections")
        check(sections[b"BTCH"][2] >= 1, "synthetic face produced a world batch")
        info_ofs = sections[b"INFO"][0]
        row_words = struct.unpack_from("<I", data, info_ofs + 4)[0]
        num_clusters = sections[b"PVSZ"][2]
        check(row_words == 1 and num_clusters == 1, "synthetic map has one PVS word and cluster")
        pvs_coded = data[sections[b"PVSZ"][0]:sections[b"PVSZ"][0] + sections[b"PVSZ"][1]]
        decoded = pvs.decode_rows(pvs_coded, row_words * 4, num_clusters)
        check(len(decoded) == 4 and decoded[0] & 1, "PVS row marks the visible batch")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_fails(fn, label):
    try:
        fn()
    except validate.BspValidationError as exc:
        check(": " in str(exc), f"{label}: message has the source path: {exc}")
        return exc
    raise AssertionError(f"{label}: expected BspValidationError")


def main():
    tests = [
        test_pvs_row_coding_and_verification,
        test_pvs_build_empty_and_failure,
        test_bsp_validation_accepts_valid_and_rejects_damage,
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"{len(tests)} map pipeline tests passed")


if __name__ == "__main__":
    main()
