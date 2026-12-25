"""Strict validation for Source and GoldSrc BSP maps.

The checks run before conversion, so damaged or truncated maps fail with a clear
message instead of producing partial geometry, lighting or entity tables.
"""

import struct

from ..bsp import (
    LUMP_BRUSHES,
    LUMP_BRUSHSIDES,
    LUMP_DISPINFO,
    LUMP_DISP_VERTS,
    LUMP_EDGES,
    LUMP_FACES,
    LUMP_FACES_HDR,
    LUMP_LEAFBRUSHES,
    LUMP_LEAFFACES,
    LUMP_LEAFS,
    LUMP_LIGHTING,
    LUMP_LIGHTING_HDR,
    LUMP_MODELS,
    LUMP_NODES,
    LUMP_PLANES,
    LUMP_SURFEDGES,
    LUMP_TEXDATA,
    LUMP_TEXDATA_STRING_DATA,
    LUMP_TEXDATA_STRING_TABLE,
    LUMP_TEXINFO,
    LUMP_VERTEXES,
    LUMP_VISIBILITY,
    SURF_BUMPLIGHT,
    parse_entities,
)

SOURCE_HEADER = 8 + 64 * 16 + 4
GOLDSRC_HEADER = 4 + 15 * 8


class BspValidationError(ValueError):
    """A BSP file is malformed or fails a structural safety check."""


def _fail(path, message):
    raise BspValidationError(f"{path}: {message}")


def validate_source_bytes(raw, path="<bsp>"):
    """Checks the Source BSP header and every lump range before parsing."""
    if len(raw) < 8:
        _fail(path, "truncated BSP header")
    ident, version = struct.unpack_from("<4si", raw, 0)
    if ident != b"VBSP":
        _fail(path, f"not a Source BSP (ident {ident!r})")
    if not 19 <= version <= 21:
        _fail(path, f"unsupported BSP version {version}")
    if len(raw) < SOURCE_HEADER:
        _fail(path, f"truncated BSP header ({len(raw)} bytes, need {SOURCE_HEADER})")
    for i in range(64):
        ofs, length, _lumpver, _fourcc = struct.unpack_from("<iii4s", raw, 8 + i * 16)
        if ofs < 0 or length < 0:
            _fail(path, f"negative lump {i} range ({ofs}, {length})")
        if length and (ofs < SOURCE_HEADER or ofs + length > len(raw)):
            _fail(path, f"lump {i} range {ofs}+{length} is outside the file ({len(raw)} bytes)")
    return version


def validate_goldsrc_bytes(raw, path="<bsp>"):
    """Checks the GoldSrc BSP v30 header and lump ranges before parsing."""
    if len(raw) < 4:
        _fail(path, "truncated GoldSrc BSP header")
    version = struct.unpack_from("<i", raw, 0)[0]
    if version != 30:
        _fail(path, f"not a Half-Life BSP (version {version})")
    if len(raw) < GOLDSRC_HEADER:
        _fail(path, f"truncated GoldSrc BSP header ({len(raw)} bytes, need {GOLDSRC_HEADER})")
    for i in range(15):
        ofs, length = struct.unpack_from("<ii", raw, 4 + i * 8)
        if ofs < 0 or length < 0:
            _fail(path, f"negative GoldSrc lump {i} range ({ofs}, {length})")
        if length and (ofs < GOLDSRC_HEADER or ofs + length > len(raw)):
            _fail(path, f"GoldSrc lump {i} range {ofs}+{length} is outside the file ({len(raw)} bytes)")
    return version


def _lump(bsp, idx, path):
    try:
        return bsp.lump(idx)
    except Exception as exc:
        _fail(path, f"cannot read lump {idx}: {exc}")


def _check_multiple(data, size, label, path):
    if len(data) % size:
        _fail(path, f"{label} lump size {len(data)} is not a multiple of {size}")


def _validate_lump_sizes(bsp, path):
    version = getattr(bsp, "version", 0)
    if version == 30:
        sizes = {
            1: (20, "planes"), 3: (12, "vertexes"), 5: (24, "nodes"), 6: (40, "texinfo"),
            7: (20, "faces"), 10: (28, "leafs"), 11: (2, "leaffaces"), 12: (4, "edges"),
            13: (4, "surfedges"), 14: (64, "models"),
        }
        for idx, (size, label) in sizes.items():
            _check_multiple(bsp.lump(idx), size, label, path)
        return
    lump_ver = bsp.lump_version(LUMP_LEAFS)
    leaf_size = 56 if lump_ver == 0 else 32
    sizes = {
        LUMP_PLANES: (20, "planes"), LUMP_VERTEXES: (12, "vertexes"), LUMP_EDGES: (4, "edges"),
        LUMP_SURFEDGES: (4, "surfedges"), LUMP_FACES: (56, "faces"), LUMP_TEXINFO: (72, "texinfo"),
        LUMP_TEXDATA: (32, "texdata"), LUMP_MODELS: (48, "models"), LUMP_NODES: (32, "nodes"),
        LUMP_LEAFS: (leaf_size, "leafs"), LUMP_LEAFFACES: (2, "leaffaces"),
        LUMP_LEAFBRUSHES: (2, "leafbrushes"), LUMP_BRUSHES: (12, "brushes"),
        LUMP_BRUSHSIDES: (8, "brushsides"), LUMP_DISPINFO: (176, "dispinfo"),
        LUMP_DISP_VERTS: (20, "disp_verts"), LUMP_TEXDATA_STRING_TABLE: (4, "texdata string table"),
    }
    for idx, (size, label) in sizes.items():
        _check_multiple(_lump(bsp, idx, path), size, label, path)
    faces_hdr = _lump(bsp, LUMP_FACES_HDR, path)
    if faces_hdr:
        _check_multiple(faces_hdr, 56, "faces_hdr", path)
    for idx, label in ((LUMP_LIGHTING, "lighting"), (LUMP_LIGHTING_HDR, "lighting_hdr")):
        data = _lump(bsp, idx, path)
        if len(data) % 4:
            _fail(path, f"{label} lump size {len(data)} is not a multiple of 4")


def _validate_texdata_strings(bsp, path):
    if getattr(bsp, "version", 0) == 30:
        return
    tdraw = _lump(bsp, LUMP_TEXDATA, path)
    strtab = _lump(bsp, LUMP_TEXDATA_STRING_TABLE, path)
    strdata = _lump(bsp, LUMP_TEXDATA_STRING_DATA, path)
    count = len(tdraw) // 32
    if count == 0:
        return
    if not strtab:
        _fail(path, "texdata strings table is empty")
    offsets = struct.unpack_from(f"<{len(strtab) // 4}i", strtab, 0)
    for i in range(count):
        name_id = struct.unpack_from("<i", tdraw, i * 32 + 12)[0]
        if not 0 <= name_id < len(offsets):
            _fail(path, f"texdata {i} has string index {name_id}, outside the {len(offsets)} strings")
        ofs = offsets[name_id]
        if ofs < 0 or ofs >= len(strdata):
            _fail(path, f"texdata {i} string offset {ofs} is outside string data ({len(strdata)} bytes)")
        if strdata.find(b"\0", ofs) < 0:
            _fail(path, f"texdata {i} string at offset {ofs} has no terminator")


def _validate_visibility(bsp, path):
    version = getattr(bsp, "version", 0)
    vis = getattr(bsp, "visibility", b"")
    if version == 30:
        n = getattr(bsp, "num_visleafs", 0)
        offsets = getattr(bsp, "_visofs", [])
        if n < 0:
            _fail(path, f"negative visible leaf count {n}")
        if not vis:
            return
        for i in range(min(n + 1, len(offsets))):
            ofs = offsets[i]
            if ofs < 0:
                continue
            if ofs >= len(vis):
                _fail(path, f"visible leaf {i} offset {ofs} is outside the visibility lump ({len(vis)} bytes)")
            c = 0
            pos = ofs
            while c < n:
                if pos >= len(vis):
                    _fail(path, f"visible leaf {i} row is truncated")
                b = vis[pos]
                pos += 1
                if b == 0:
                    if pos >= len(vis):
                        _fail(path, f"visible leaf {i} row has a truncated run")
                    run = vis[pos]
                    pos += 1
                    if run == 0:
                        _fail(path, f"visible leaf {i} row has a zero-length run")
                    c += 8 * run
                else:
                    c += 8
        return
    if len(vis) == 0:
        return
    if len(vis) < 4:
        _fail(path, f"visibility lump is too short ({len(vis)} bytes)")
    n = struct.unpack_from("<i", vis, 0)[0]
    if n < 0:
        _fail(path, f"negative visibility cluster count {n}")
    if len(vis) < 4 + 8 * n:
        _fail(path, f"visibility table for {n} clusters is truncated ({len(vis)} bytes)")
    for c in range(n):
        ofs = struct.unpack_from("<i", vis, 4 + 8 * c)[0]
        if ofs < 0 or ofs >= len(vis):
            _fail(path, f"visibility row {c} offset {ofs} is outside the visibility lump ({len(vis)} bytes)")
        pos = ofs
        bit = 0
        while bit < n:
            if pos >= len(vis):
                _fail(path, f"visibility row {c} is truncated")
            b = vis[pos]
            pos += 1
            if b == 0:
                if pos >= len(vis):
                    _fail(path, f"visibility row {c} has a truncated run")
                run = vis[pos]
                pos += 1
                if run == 0:
                    _fail(path, f"visibility row {c} has a zero-length run")
                bit += 8 * run
            else:
                bit += 8


def _face_count(bsp):
    faces = getattr(bsp, "faces", []) or []
    hdr = getattr(bsp, "faces_hdr", None) or []
    return len(faces) if faces else len(hdr)


def _validate_faces(bsp, path):
    planes = getattr(bsp, "planes", []) or []
    texinfo = getattr(bsp, "texinfo", []) or []
    texdata = getattr(bsp, "texdata", []) or []
    vertexes = getattr(bsp, "vertexes", []) or []
    edges = getattr(bsp, "edges", []) or []
    surfedges = getattr(bsp, "surfedges", []) or []
    dispinfo = getattr(bsp, "dispinfo", []) or []
    disp_verts = getattr(bsp, "disp_verts", []) or []
    faces = getattr(bsp, "faces", []) or []
    hdr = getattr(bsp, "faces_hdr", None) or []
    lighting_len = len(getattr(bsp, "lighting", b"")) or len(getattr(bsp, "lighting_hdr", b""))
    hdr_lighting_len = len(getattr(bsp, "lighting_hdr", b"")) or lighting_len
    face_count = _face_count(bsp)
    goldsrc = getattr(bsp, "version", 0) == 30

    for label, flist, light_len in (("faces", faces, lighting_len), ("faces_hdr", hdr, hdr_lighting_len)):
        if not flist:
            continue
        for fi, f in enumerate(flist):
            where = f"{label}[{fi}]"
            if not 0 <= f.planenum < len(planes):
                _fail(path, f"{where} plane index {f.planenum} is outside {len(planes)} planes")
            ti_idx = f.texinfo
            if ti_idx == -1:
                continue
            if not 0 <= ti_idx < len(texinfo):
                _fail(path, f"{where} texinfo index {ti_idx} is outside {len(texinfo)} texinfo records")
            ti = texinfo[ti_idx]
            if not 0 <= ti.texdata < len(texdata):
                _fail(path, f"{where} texdata index {ti.texdata} is outside {len(texdata)} textures")
            if f.firstedge < 0 or f.numedges < 0 or f.firstedge + f.numedges > len(surfedges):
                _fail(path, f"{where} edge range {f.firstedge}+{f.numedges} is outside {len(surfedges)} surfedges")
            for k in range(f.numedges):
                se = surfedges[f.firstedge + k]
                edge_i = se if se >= 0 else -se
                if edge_i < 0 or edge_i >= len(edges):
                    _fail(path, f"{where} surfedge {f.firstedge + k} references edge {se}, outside {len(edges)} edges")
                a, b = edges[edge_i]
                if a >= len(vertexes) or b >= len(vertexes):
                    _fail(path, f"{where} edge {edge_i} references vertex ({a}, {b}), outside {len(vertexes)} vertices")
            if f.dispinfo < -1 or (f.dispinfo >= 0 and f.dispinfo >= len(dispinfo)):
                _fail(path, f"{where} dispinfo index {f.dispinfo} is outside {len(dispinfo)} records")
            if f.dispinfo >= 0:
                di = dispinfo[f.dispinfo]
                if not 0 <= di.power <= 4:
                    _fail(path, f"{where} displacement has invalid power {di.power}")
                if di.vert_start < 0:
                    _fail(path, f"{where} displacement has negative vertex start {di.vert_start}")
                side = (1 << di.power) + 1
                if di.vert_start + side * side > len(disp_verts):
                    _fail(path, f"{where} displacement vertices {di.vert_start}+{side * side} "
                                f"are outside {len(disp_verts)} displacement vertices")
            if f.lm_size[0] < 0 or f.lm_size[1] < 0:
                _fail(path, f"{where} has negative lightmap size {f.lm_size}")
            if f.lightofs < -1:
                _fail(path, f"{where} has invalid lightmap offset {f.lightofs}")
            styles = tuple(f.styles)
            if goldsrc:
                # GoldSrc faces have one lightmap; the four style bytes are not Source style slots.
                slots = 1 if f.lightofs >= 0 else 0
            else:
                slots = 0
                for s in styles:
                    if s == 255:
                        break
                    slots += 1
            if f.lightofs >= 0 and slots:
                w = f.lm_size[0] + 1
                h = f.lm_size[1] + 1
                per_style = w * h * (4 if ti.flags & SURF_BUMPLIGHT else 1)
                needed = f.lightofs + slots * per_style * 4
                if needed > light_len:
                    _fail(path, f"{where} lightmap range {f.lightofs}+{needed - f.lightofs} "
                                f"is outside the {light_len}-byte lighting lump")

    if hdr and faces and len(hdr) != len(faces):
        _fail(path, f"faces_hdr has {len(hdr)} records but faces has {len(faces)}")

    for di, d in enumerate(dispinfo):
        if not 0 <= d.map_face < face_count:
            _fail(path, f"dispinfo[{di}] map_face {d.map_face} is outside {face_count} faces")
        if not 0 <= d.power <= 4:
            _fail(path, f"dispinfo[{di}] has invalid power {d.power}")
        if d.vert_start < 0:
            _fail(path, f"dispinfo[{di}] has negative vertex start {d.vert_start}")
        side = (1 << d.power) + 1
        if d.vert_start + side * side > len(disp_verts):
            _fail(path, f"dispinfo[{di}] vertices {d.vert_start}+{side * side} "
                        f"are outside {len(disp_verts)} displacement vertices")


def _validate_topology(bsp, path):
    planes = getattr(bsp, "planes", []) or []
    nodes = getattr(bsp, "nodes", []) or []
    leafs = getattr(bsp, "leafs", []) or []
    models = getattr(bsp, "models", []) or []
    leaffaces = getattr(bsp, "leaffaces", []) or []
    leafbrushes = getattr(bsp, "leafbrushes", []) or []
    brushes = getattr(bsp, "brushes", []) or []
    brushsides = getattr(bsp, "brushsides", []) or []
    texinfo = getattr(bsp, "texinfo", []) or []
    texdata = getattr(bsp, "texdata", []) or []
    face_count = _face_count(bsp)

    if not models:
        _fail(path, "BSP has no models")
    num_clusters = bsp.num_clusters()
    if num_clusters < 0:
        _fail(path, f"negative cluster count {num_clusters}")
    goldsrc = getattr(bsp, "version", 0) == 30
    for li, leaf in enumerate(leafs):
        if leaf.cluster != -1 and not 0 <= leaf.cluster < num_clusters:
            _fail(path, f"leaf[{li}] cluster {leaf.cluster} is outside 0..{num_clusters - 1} (or -1)")
        if leaf.firstleafface < 0 or leaf.numleaffaces < 0 \
                or leaf.firstleafface + leaf.numleaffaces > len(leaffaces):
            _fail(path, f"leaf[{li}] face range {leaf.firstleafface}+{leaf.numleaffaces} "
                        f"is outside {len(leaffaces)} leaf faces")
        for k in range(leaf.firstleafface, leaf.firstleafface + leaf.numleaffaces):
            if leaffaces[k] >= face_count:
                _fail(path, f"leaf[{li}] face index {leaffaces[k]} is outside {face_count} faces")
        if leaf.firstleafbrush < 0 or leaf.numleafbrushes < 0 \
                or leaf.firstleafbrush + leaf.numleafbrushes > len(leafbrushes):
            _fail(path, f"leaf[{li}] brush range {leaf.firstleafbrush}+{leaf.numleafbrushes} "
                        f"is outside {len(leafbrushes)} leaf brushes")
        for k in range(leaf.firstleafbrush, leaf.firstleafbrush + leaf.numleafbrushes):
            if leafbrushes[k] >= len(brushes):
                _fail(path, f"leaf[{li}] brush index {leafbrushes[k]} is outside {len(brushes)} brushes")

    for ni, node in enumerate(nodes):
        if not 0 <= node.planenum < len(planes):
            _fail(path, f"node[{ni}] plane index {node.planenum} is outside {len(planes)} planes")
        for ci, child in enumerate(node.children):
            if child >= 0:
                if child >= len(nodes):
                    _fail(path, f"node[{ni}] child {ci} references node {child}, outside {len(nodes)} nodes")
            else:
                leaf_i = -1 - child
                if not 0 <= leaf_i < len(leafs):
                    _fail(path, f"node[{ni}] child {ci} references leaf {leaf_i}, outside {len(leafs)} leaves")
        for attr in ("firstface", "numfaces"):
            if hasattr(node, attr) and getattr(node, attr) < 0:
                _fail(path, f"node[{ni}] has negative {attr}")
        if not goldsrc and hasattr(node, "firstface") and hasattr(node, "numfaces"):
            if node.firstface + node.numfaces > face_count:
                _fail(path, f"node[{ni}] face range {node.firstface}+{node.numfaces} is outside {face_count} faces")

    for mi, model in enumerate(models):
        if not goldsrc and (not 0 <= model.firstface or model.numfaces < 0
                            or model.firstface + model.numfaces > face_count):
            _fail(path, f"model[{mi}] face range {model.firstface}+{model.numfaces} is outside {face_count} faces")
        hn = model.headnode
        if hn < 0:
            if len(nodes) or hn != -1:
                _fail(path, f"model[{mi}] headnode {hn} is invalid")
        elif hn >= len(nodes):
            _fail(path, f"model[{mi}] headnode {hn} is outside {len(nodes)} nodes")

    for ti, t in enumerate(texinfo):
        if not 0 <= t.texdata < len(texdata):
            _fail(path, f"texinfo[{ti}] texdata index {t.texdata} is outside {len(texdata)} textures")
    for bi, brush in enumerate(brushes):
        if brush.firstside < 0 or brush.numsides < 0 or brush.firstside + brush.numsides > len(brushsides):
            _fail(path, f"brush[{bi}] side range {brush.firstside}+{brush.numsides} "
                        f"is outside {len(brushsides)} brush sides")
    for si, side in enumerate(brushsides):
        if not 0 <= side.planenum < len(planes):
            _fail(path, f"brushside[{si}] plane index {side.planenum} is outside {len(planes)} planes")


def _validate_entities(bsp, path):
    try:
        ents = parse_entities(getattr(bsp, "entities_text", ""))
    except Exception as exc:
        _fail(path, f"cannot parse entity lump: {exc}")
    models = getattr(bsp, "models", []) or []
    for i, e in enumerate(ents):
        model = e.get("model", "")
        if model.startswith("*"):
            try:
                mi = int(model[1:])
            except ValueError:
                _fail(path, f"entity {i} has invalid brush model {model!r}")
            if not 0 <= mi < len(models):
                _fail(path, f"entity {i} model index {mi} is outside {len(models)} models")


def validate_bsp(bsp, path=None):
    """Validates a parsed Source or GoldSrc BSP. Raises BspValidationError on bad input."""
    label = path or getattr(bsp, "path", None) or "<bsp>"
    raw = getattr(bsp, "raw", None)
    if raw is not None:
        if getattr(bsp, "version", 0) == 30:
            validate_goldsrc_bytes(raw, label)
        else:
            validate_source_bytes(raw, label)
    _validate_lump_sizes(bsp, label)
    _validate_visibility(bsp, label)
    _validate_faces(bsp, label)
    _validate_topology(bsp, label)
    _validate_texdata_strings(bsp, label)
    _validate_entities(bsp, label)
    return True
