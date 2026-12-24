"""Reader for Source studio models (.mdl + .vvd + .dx90.vtx) with prop physics info from .phy.

It extracts one static mesh per model (body part 0 / sub-model 0 / skin 0), picking the most
detailed LOD that fits a triangle budget, since the PSP can't afford full-detail props. The PSP-1000's
low-detail packs pass root_lod=2, like Source's r_rootlod (Model Detail: Low), to start from a coarser LOD.
"""

import re
import struct

MDL_VERTEX_SIZE = 48
MDL_MODEL_SIZE = 148  # mstudiomodel_t: a bodypart's sub-models follow one another


def _cstr(data, ofs):
    end = data.index(b"\0", ofs)
    return data[ofs:end].decode("latin-1")


class ModelMesh:
    def __init__(self, material):
        self.material = material  # materials/ path without extension
        self.group = ""           # the bodypart it came from
        self.verts = []           # (u, v, nx, ny, nz, x, y, z)
        self.bones = []           # per vertex: the bone it follows (rigid skinning)
        self.tris = []
        self.src = []             # per vertex: its index in the MDL mesh (what face flexes refer to)
        self.mdl_ofs = None       # the mstudiomesh_t in the .mdl, for its flexes (faces.py)
        self.key = None           # (bodypart, mesh): the same mesh in another LOD has the same key


class StudioModel:
    def __init__(self, name):
        self.name = name
        self.meshes = []
        self.mins = None
        self.maxs = None
        self.mass = None
        self.surfaceprop = None
        self.lod = 0
        self.num_lods = 1
        self.tris = 0


def _vvd_vertices(vvd):
    if len(vvd) < 64 or vvd[:4] != b"IDSV":
        raise ValueError("bad VVD")
    lod_counts = struct.unpack_from("<8i", vvd, 16)
    num_fixups, fixup_start, vert_start = struct.unpack_from("<3i", vvd, 48)
    if vert_start < 0 or vert_start > len(vvd):
        raise ValueError("bad VVD vertex data")
    available = (len(vvd) - vert_start) // MDL_VERTEX_SIZE
    if available <= 0:
        raise ValueError("bad VVD vertex data")
    raw_count = lod_counts[0]
    if raw_count <= 0 or raw_count > available:
        raw_count = available
    fixups = []
    if num_fixups > 0:
        if fixup_start < 0 or fixup_start + num_fixups * 12 > len(vvd):
            raise ValueError("bad VVD fixup table")
        need = raw_count
        for f in range(num_fixups):
            lod, src, n = struct.unpack_from("<3i", vvd, fixup_start + f * 12)
            if lod < 0 or n == 0:
                continue
            if src < 0 or n < 0 or src + n > available:
                raise ValueError("bad VVD fixup range")
            fixups.append((src, n))
            need = max(need, src + n)
        raw_count = need
    raw = []
    for i in range(raw_count):
        o = vert_start + i * MDL_VERTEX_SIZE
        weights = struct.unpack_from("<3f", vvd, o)
        bones = vvd[o + 12 : o + 15]
        nbones = max(1, min(3, vvd[o + 15]))
        bone = bones[max(range(nbones), key=lambda k: weights[k])]  # rigid skinning: the strongest bone
        pos = struct.unpack_from("<3f", vvd, o + 16)
        nrm = struct.unpack_from("<3f", vvd, o + 28)
        uv = struct.unpack_from("<2f", vvd, o + 40)
        raw.append((uv, nrm, pos, bone))
    if not fixups:
        return raw
    # The LOD 0 buffer is every fixup range in order. Lower LODs index into the same buffer.
    out = []
    for src, n in fixups:
        out.extend(raw[src : src + n])
    return out if out else raw


class _Vtx:
    """VTX layout walker. Strip-group headers are 25 bytes in the classic (v44-v48) layout and 33
    bytes for MDL v49 (Portal 2), with strip headers 27 or 35 bytes. Meshes with bit 0x80 set in their
    flags always use the wider headers. The whole structure is bounds checked so a wrong layout guess
    is not accepted just because the first mesh happens to parse."""

    def __init__(self, data, sg_size):
        self.d = data
        self.sg_size = sg_size
        if len(data) < 36:
            raise ValueError("bad VTX")
        self.num_lods = struct.unpack_from("<i", data, 20)[0]
        self.num_bp, self.bp_ofs = struct.unpack_from("<ii", data, 28)
        if not 0 <= self.num_lods <= 64 or not 0 <= self.num_bp <= 1024:
            raise ValueError("bad VTX header")
        if self.num_bp and not 0 <= self.bp_ofs <= len(data) - 8:
            raise ValueError("bad VTX bodypart table")
        self._cache = {}

    def _check(self, ofs, size):
        if size < 0 or ofs < 0 or ofs + size > len(self.d):
            raise ValueError("VTX offset out of range")

    def _mesh_sg_size(self, mesh_flags):
        return 33 if (mesh_flags & 0x80) else self.sg_size

    def _lod_meshes(self, bp, model, lod):
        """Yields, per mesh, a list of (orig_mesh_vert_id, ...) triangles."""
        d = self.d
        if bp < 0 or bp >= self.num_bp or model < 0 or lod < 0:
            raise ValueError("VTX index out of range")
        bpo = self.bp_ofs + bp * 8
        self._check(bpo, 8)
        num_models, mofs = struct.unpack_from("<ii", d, bpo)
        if not 0 <= num_models <= 4096 or mofs < 0 or model >= num_models:
            raise ValueError("VTX model out of range")
        mo = bpo + mofs + model * 8
        self._check(mo, 8)
        num_lods, lofs = struct.unpack_from("<ii", d, mo)
        if not 0 <= num_lods <= 64 or lofs < 0 or lod >= num_lods:
            raise ValueError("VTX LOD out of range")
        lo = mo + lofs + lod * 12
        self._check(lo, 12)
        num_meshes, meofs = struct.unpack_from("<ii", d, lo)
        if not 0 <= num_meshes <= 65536 or meofs < 0:
            raise ValueError("VTX mesh table out of range")
        meshes = []
        for k in range(num_meshes):
            meo = lo + meofs + k * 9
            self._check(meo, 9)
            num_sg, sgofs = struct.unpack_from("<ii", d, meo)
            mesh_flags = d[meo + 8]
            if not 0 <= num_sg <= 4096 or sgofs < 0:
                raise ValueError("VTX strip group table out of range")
            sg_size = self._mesh_sg_size(mesh_flags)
            tris = []
            for g in range(num_sg):
                sgo = meo + sgofs + g * sg_size
                self._check(sgo, sg_size)
                nverts, vofs, nidx, iofs, nstrips, sofs = struct.unpack_from("<6i", d, sgo)
                if nverts < 0 or nverts > 65536 or nidx < 0 or nstrips < 0 or nstrips > 65536:
                    raise ValueError("bad VTX counts")
                if vofs < 0 or iofs < 0 or sofs < 0:
                    raise ValueError("bad VTX offsets")
                sg_flags = d[sgo + 24]
                strip_size = 35 if (sg_size == 33 or (sg_flags & 0x80)) else 27
                self._check(sgo + vofs, nverts * 9)
                self._check(sgo + iofs, nidx * 2)
                self._check(sgo + sofs, nstrips * strip_size)
                vids = [struct.unpack_from("<H", d, sgo + vofs + v * 9 + 4)[0] for v in range(nverts)]
                idx = struct.unpack_from(f"<{nidx}H", d, sgo + iofs) if nidx else ()
                if nidx and (nverts == 0 or max(idx) >= nverts):
                    raise ValueError("VTX index out of range")
                for s in range(nstrips):
                    so = sgo + sofs + s * strip_size
                    self._check(so, 19)
                    s_nidx, s_iofs = struct.unpack_from("<ii", d, so)
                    if s_nidx < 0 or s_iofs < 0 or s_iofs + s_nidx > nidx:
                        raise ValueError("bad VTX strip range")
                    flags = d[so + 18]
                    sub = idx[s_iofs : s_iofs + s_nidx]
                    if flags & 2:  # triangle strip
                        for t in range(len(sub) - 2):
                            a, b, c = sub[t], sub[t + 1], sub[t + 2]
                            if a == b or b == c or a == c:
                                continue
                            tri = (a, b, c) if t % 2 == 0 else (b, a, c)
                            va, vb, vc = vids[tri[0]], vids[tri[1]], vids[tri[2]]
                            if len({va, vb, vc}) == 3:
                                tris.append((va, vb, vc))
                    else:
                        for t in range(0, len(sub) - 2, 3):
                            a, b, c = sub[t], sub[t + 1], sub[t + 2]
                            if a == b or b == c or a == c:
                                continue
                            va, vb, vc = vids[a], vids[b], vids[c]
                            if len({va, vb, vc}) == 3:
                                tris.append((va, vb, vc))
            meshes.append(tris)
        return meshes

    def lod_meshes(self, bp, model, lod):
        key = (bp, model, lod)
        cached = self._cache.get(key)
        if cached is None:
            cached = self._lod_meshes(bp, model, lod)
            self._cache[key] = cached
        return list(cached)

    def check_tree(self):
        """Returns (parsed_lods, bad_lods); raises ValueError only when the header itself is unusable."""
        ok = bad = 0
        for bp in range(self.num_bp):
            bpo = self.bp_ofs + bp * 8
            self._check(bpo, 8)
            num_models, mofs = struct.unpack_from("<ii", self.d, bpo)
            if not 0 <= num_models <= 4096 or mofs < 0:
                raise ValueError("bad VTX bodypart")
            for m in range(num_models):
                mo = bpo + mofs + m * 8
                self._check(mo, 8)
                num_lods, lofs = struct.unpack_from("<ii", self.d, mo)
                if not 0 <= num_lods <= 64 or lofs < 0:
                    bad += 1
                    continue
                for lod in range(min(num_lods, max(1, self.num_lods))):
                    try:
                        self.lod_meshes(bp, m, lod)
                        ok += 1
                    except (struct.error, IndexError, ValueError):
                        bad += 1
        return ok, bad


def _load_vtx(fs, base):
    for ext in (".dx90.vtx", ".dx80.vtx", ".sw.vtx", ".vtx"):
        d = fs.read(base + ext)
        if d:
            return d
    return None


def _open_vtx(data, version):
    """Opens a VTX file after checking both header layouts; the MDL version picks the preferred one."""
    order = (33, 25) if version >= 49 else (25, 33)
    best = None
    best_score = None
    for sg_size in order:
        try:
            v = _Vtx(data, sg_size)
            ok, bad = v.check_tree()
        except (struct.error, IndexError, ValueError):
            continue
        score = (bad, -ok)
        if best is None or score < best_score:
            best, best_score = v, score
        if bad == 0 and ok > 0:
            break
    return best


def _phy_mass(phy):
    if not phy:
        return None
    masses = re.findall(rb'"mass"\s*"([0-9.]+)"', phy)
    if not masses:
        return None
    try:
        return sum(float(m) for m in masses)
    except ValueError:
        return None


def load_model(fs, mdl_path, max_tris, skin=0, decimate=True, bodygroups=None, force_lod=None, root_lod=0,
               strict=False):
    """bodygroups: {bodypart name prefix: sub-model index} to show other than each bodypart's first
    (e.g. {"headcrab": 1} puts the headcrab on a zombie). Meshes remember their bodypart in .group.
    force_lod: that LOD whatever its size (None if the model has no such LOD), never decimated.
    root_lod: the LOD to start from, like Source's r_rootlod (2 = Model Detail: Low; 0 = the most
    detailed LOD that fits). It is clamped to the model's valid LODs; models with no coarser LOD get
    simplified to max_tris when they are over it. strict: simplify whenever the model is over max_tris,
    not only past the 1.5x tolerance (for a shared budget between models)."""
    mdl = fs.read(mdl_path)
    if mdl is None or mdl[:4] != b"IDST":
        return None
    base = mdl_path[:-4]
    vvd = fs.read(base + ".vvd")
    vtx_data = _load_vtx(fs, base)
    if not vvd or not vtx_data:
        return None
    try:
        version = struct.unpack_from("<i", mdl, 4)[0]
        num_tex, tex_ofs, num_cd, cd_ofs = struct.unpack_from("<4i", mdl, 204)
        num_skinref, num_skinfam, skin_ofs = struct.unpack_from("<3i", mdl, 220)
        num_bp, bp_ofs = struct.unpack_from("<2i", mdl, 232)
        textures = []
        for i in range(num_tex):
            o = tex_ofs + i * 64
            textures.append(_cstr(mdl, o + struct.unpack_from("<i", mdl, o)[0]))
        cdmats = [_cstr(mdl, struct.unpack_from("<i", mdl, cd_ofs + 4 * i)[0]) for i in range(num_cd)]
        family = skin if 0 <= skin < num_skinfam else 0
        skin0 = list(struct.unpack_from(f"<{num_skinref}h", mdl, skin_ofs + family * num_skinref * 2)) if num_skinref else []
        verts = _vvd_vertices(vvd)
    except (struct.error, IndexError, ValueError):
        return None
    vtx = _open_vtx(vtx_data, version)
    if vtx is None:
        return None

    m = StudioModel(mdl_path)
    phy = fs.read(base + ".phy")
    m.mass = _phy_mass(phy)
    sp = re.findall(rb'"surfaceprop"\s*"([^"]+)"', phy or b"")
    if sp:
        m.surfaceprop = sp[0].decode("latin-1")
    else:
        try:
            m.surfaceprop = _cstr(mdl, struct.unpack_from("<i", mdl, 308)[0])
        except (ValueError, struct.error, IndexError):
            m.surfaceprop = None

    def submodel(bp):
        bpo = bp_ofs + bp * 16
        name_ofs = struct.unpack_from("<i", mdl, bpo)[0]
        name = _cstr(mdl, bpo + name_ofs).lower()
        for prefix, k in (bodygroups or {}).items():
            if name.startswith(prefix):
                return name, k
        return name, 0

    # Collect the selected sub-model of every bodypart, and validate each LOD as a whole before using
    # it: a missing or broken embedded LOD must fall back to another valid one, not leak bad indices.
    bodyparts = []
    for bp in range(num_bp):
        bpo = bp_ofs + bp * 16
        try:
            _name, num_models, _base, model_ofs = struct.unpack_from("<4i", mdl, bpo)
            group, sub = submodel(bp)
        except (struct.error, ValueError, IndexError):
            continue
        if num_models <= 0:
            continue
        if not 0 <= sub < num_models:
            sub = 0
        try:
            mo = bpo + model_ofs + sub * MDL_MODEL_SIZE
            num_meshes, mesh_ofs, num_verts, vert_index = struct.unpack_from("<4i", mdl, mo + 72)
            num_eyes, eye_ofs = struct.unpack_from("<2i", mdl, mo + 100)
            if num_meshes < 0 or num_meshes > 65536:
                continue
            mesh_defs = []
            for k in range(num_meshes):
                meo = mo + mesh_ofs + k * 116
                material, _midx, mesh_nverts, vert_ofs = struct.unpack_from("<4i", mdl, meo)
                mat_type, mat_param = struct.unpack_from("<2i", mdl, meo + 24)
                mesh_defs.append((meo, material, mesh_nverts, vert_ofs, mat_type, mat_param))
        except (struct.error, ValueError, IndexError):
            continue
        if not mesh_defs:
            continue
        bodyparts.append({
            "bp": bp, "group": group, "sub": sub, "mo": mo, "num_verts": num_verts,
            "vert_base": vert_index // MDL_VERTEX_SIZE, "num_eyes": num_eyes, "eye_ofs": eye_ofs,
            "meshes": mesh_defs,
        })
    if not bodyparts:
        return None

    def parse_lod(lod):
        chunks = []
        total = 0
        for info in bodyparts:
            try:
                vm = vtx.lod_meshes(info["bp"], info["sub"], lod)
            except (struct.error, IndexError, ValueError):
                return None
            if len(vm) != len(info["meshes"]):
                return None
            base_idx = info["vert_base"]
            num_verts = info["num_verts"]
            if base_idx < 0 or num_verts < 0:
                return None
            for k, mdef in enumerate(info["meshes"]):
                tris = vm[k]
                if not tris:
                    continue
                mesh_nverts, vert_ofs = mdef[2], mdef[3]
                if mesh_nverts < 0 or vert_ofs < 0:
                    return None
                mvid = max(max(t) for t in tris)
                if mvid >= mesh_nverts or vert_ofs + mvid >= num_verts or base_idx + vert_ofs + mvid >= len(verts):
                    return None
                total += len(tris)
            chunks.append(vm)
        if total <= 0:
            return None
        return chunks, total

    # Choose the most detailed valid LOD within the budget; otherwise the valid one with the fewest
    # triangles (not simply the last: some models' last LOD has more than the one before it).
    num_lods = max(1, vtx.num_lods)
    lod_data = [None] * num_lods
    lod_counts = [None] * num_lods
    for lod in range(num_lods):
        parsed = parse_lod(lod)
        if parsed is not None:
            lod_data[lod] = parsed
            lod_counts[lod] = parsed[1]
    valid_lods = [lod for lod in range(num_lods) if lod_data[lod] is not None]
    if not valid_lods:
        return None
    if force_lod is not None:
        if force_lod not in valid_lods:
            return None
        chosen = force_lod
        decimate = False
    else:
        # Low detail starts at a coarser LOD (root_lod), clamped to the coarsest one the model has.
        start = max(0, min(int(root_lod), max(valid_lods)))
        fitting = [lod for lod in valid_lods if lod >= start and lod_counts[lod] <= max_tris]
        if fitting:
            chosen = fitting[0]
        else:
            chosen = min(valid_lods, key=lambda lod: (lod_counts[lod], lod))
    m.lod = chosen
    m.num_lods = num_lods

    chosen_chunks = lod_data[chosen][0]
    lod0_chunks = lod_data[0][0] if chosen > 0 and lod_data[0] is not None else None
    for bi, info in enumerate(bodyparts):
        group, mo = info["group"], info["mo"]
        vtx_meshes = chosen_chunks[bi]
        base_idx = info["vert_base"]
        num_eyes, eye_ofs = info["num_eyes"], info["eye_ofs"]
        for k, mdef in enumerate(info["meshes"]):
            meo, material, _mesh_nverts, vert_ofs, mat_type, mat_param = mdef
            tris_src = vtx_meshes[k]
            if mat_type == 1 and chosen > 0 and lod0_chunks is not None and bi < len(lod0_chunks) and k < len(lod0_chunks[bi]):
                # Valve's low LODs drop the eyeballs, leaving empty sockets. They're tiny, so keep the full ones.
                tris_src = lod0_chunks[bi][k]
            tex_idx = skin0[material] if 0 <= material < len(skin0) else material
            tex_name = textures[tex_idx] if 0 <= tex_idx < len(textures) else ""
            mesh = ModelMesh(_resolve_material(fs, cdmats, tex_name))
            mesh.group = group
            mesh.mdl_ofs = meo
            mesh.key = (info["bp"], k)
            remap = {}
            for tri in tris_src:
                out = []
                for vid in tri:
                    gi = base_idx + vert_ofs + vid
                    if gi < 0 or gi >= len(verts):
                        out = []
                        break
                    li = remap.get(gi)
                    if li is None:
                        uv, n, p, bone = verts[gi]
                        li = len(mesh.verts)
                        remap[gi] = li
                        mesh.verts.append((uv[0], uv[1], n[0], n[1], n[2], p[0], p[1], p[2]))
                        mesh.bones.append(bone)
                        mesh.src.append(vid)
                    out.append(li)
                if len(out) == 3 and len(set(out)) == 3:
                    mesh.tris.append(tuple(out))
            if mat_type == 1 and 0 <= mat_param < num_eyes and mesh.verts:
                try:
                    _project_eyeball(mdl, mo + eye_ofs + mat_param * 172, mesh)
                except (struct.error, ValueError, IndexError):
                    pass
            if mesh.tris:
                m.meshes.append(mesh)
                m.tris += len(mesh.tris)

    # A mesh drawn twice (some ports put the whole body in two bodyparts) only costs triangles and z-fights
    seen = set()
    unique = []
    for mesh in m.meshes:
        sig = (mesh.material, tuple(mesh.tris), tuple(v[5:8] for v in mesh.verts))
        if sig not in seen:
            seen.add(sig)
            unique.append(mesh)
    m.meshes = unique
    m.tris = sum(len(mesh.tris) for mesh in m.meshes)
    if not m.meshes:
        return None
    pts = [v[5:8] for mesh in m.meshes for v in mesh.verts]
    m.mins = tuple(min(p[k] for p in pts) for k in range(3))
    m.maxs = tuple(max(p[k] for p in pts) for k in range(3))
    if m.tris > max_tris * (1.0 if (strict or root_lod > 0) else 1.5) and decimate:
        _decimate(m, max_tris)
    _fix_winding(m)
    return m


def pose_in_sequence(fs, mdl_path, m, label=""):
    """Moves an animated model's vertices to the first frame of a sequence (label, or its first one).

    Source draws a prop_dynamic in its default animation, not in the reference pose its vertices are
    stored in, and some models' reference pose is turned or opened (TF2's resupply locker faced the wall).
    Returns True if anything moved."""
    from .animation import AnimDesc, Skeleton

    try:
        sk = Skeleton(fs, mdl_path)
        seqs = sk.base.sequences()
    except (ValueError, struct.error, IndexError):
        return False
    if len(sk.bones) < 2 or not seqs:
        return False
    pick = next((s for s in seqs if label and s[0].lower() == label.lower()), seqs[0])
    if not 0 <= pick[2] < sk.base.num_anims:
        return False
    try:
        skin = sk.skin_matrices(sk.local_pose(0, AnimDesc(sk.base, pick[2]), 0.0))
    except (struct.error, IndexError, KeyError):
        return False
    ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    if all(abs(s[r][c] - ident[r][c]) < 1e-3 for s in skin for r in range(3) for c in range(4)):
        return False
    for mesh in m.meshes:
        out = []
        for v, b in zip(mesh.verts, mesh.bones):
            s = skin[b] if 0 <= b < len(skin) else ident
            n = [s[r][0] * v[2] + s[r][1] * v[3] + s[r][2] * v[4] for r in range(3)]
            p = [s[r][0] * v[5] + s[r][1] * v[6] + s[r][2] * v[7] + s[r][3] for r in range(3)]
            out.append((v[0], v[1], *n, *p))
        mesh.verts = out
    pts = [v[5:8] for mesh in m.meshes for v in mesh.verts]
    m.mins = tuple(min(p[k] for p in pts) for k in range(3))
    m.maxs = tuple(max(p[k] for p in pts) for k in range(3))
    return True


def _cluster(mesh, cell, uv_cells):
    """Vertex clustering: vertices in the same grid cell (and roughly the same UV) merge into one."""
    keymap = {}
    verts = []
    bones = []
    src = []
    remap = []
    for i, v in enumerate(mesh.verts):
        key = (int(v[5] // cell), int(v[6] // cell), int(v[7] // cell), int(v[0] * uv_cells), int(v[1] * uv_cells))
        idx = keymap.get(key)
        if idx is None:
            idx = len(verts)
            keymap[key] = idx
            verts.append(v)
            bones.append(mesh.bones[i] if i < len(mesh.bones) else 0)
            src.append(mesh.src[i] if i < len(mesh.src) else -1)
        remap.append(idx)
    tris = []
    seen = set()
    for a, b, c in mesh.tris:
        t = (remap[a], remap[b], remap[c])
        if t[0] == t[1] or t[1] == t[2] or t[0] == t[2]:
            continue
        key = tuple(sorted(t))
        if key in seen:
            continue
        seen.add(key)
        tris.append(t)
    return verts, bones, tris, src


def _decimate(m, target):
    """Shrinks a model without a fitting embedded LOD by edge collapse. Vertex clustering tears
    detailed props and viewmodels apart at their UV seams, so all callers use the QEM path now."""
    _qem_decimate(m, target)


def _split_budget(counts, target, weights=None):
    """Splits a triangle budget across parts by importance (surface area x triangle count when
    weights are given), keeping up to four triangles for small parts within a limited floor pool.
    Tiny detailed pieces still survive, but many of them cannot take the budget from the main shape."""
    total = sum(counts)
    if total <= target or total <= 0:
        return list(counts)
    n = len(counts)
    budget = [0] * n
    active = [i for i, c in enumerate(counts) if c > 0]
    if not active:
        return budget
    w = [max(0.0, float(weights[i])) if (weights is not None and i < len(weights)) else float(counts[i])
         for i in range(n)]
    if sum(w[i] for i in active) <= 0:
        w = [float(c) for c in counts]
    if target < len(active):
        for i in sorted(active, key=lambda i: (w[i], counts[i]), reverse=True)[:max(0, target)]:
            budget[i] = 1
        return budget
    for i in active:
        budget[i] = 1
    extra = target - len(active)
    if extra <= 0:
        return budget
    # Keep up to four triangles on every part, but spend at most a fifth of the budget on those
    # floors; other small parts get one triangle each and the rest goes by importance.
    floor_pool = min(extra, max(0, target // 5))
    while floor_pool > 0:
        changed = False
        for i in sorted(active, key=lambda i: counts[i]):
            if floor_pool <= 0:
                break
            if budget[i] < min(counts[i], 4):
                budget[i] += 1
                floor_pool -= 1
                changed = True
        if not changed:
            break
    left = target - sum(budget)
    # Water-fill the rest by weight, never assigning a part more than its own triangle count.
    cand = [i for i in active if budget[i] < counts[i] and w[i] > 0]
    while left > 0 and cand:
        tw = sum(w[i] for i in cand)
        if tw <= 0:
            break
        shares = [left * w[i] / tw for i in cand]
        added = 0
        for k, i in enumerate(cand):
            room = counts[i] - budget[i]
            add = min(room, int(shares[k]))
            budget[i] += add
            left -= add
            added += add
        cand = [i for i in cand if budget[i] < counts[i] and w[i] > 0]
        if added == 0:
            if not cand or left <= 0:
                break
            # Everything left has a share below one triangle: give one to the biggest remainder.
            k = max(range(len(cand)), key=lambda j: shares[j] - int(shares[j])) if len(cand) == len(shares) else 0
            i = cand[k]
            budget[i] += 1
            left -= 1
            cand = [i for i in cand if budget[i] < counts[i] and w[i] > 0]
    return budget


def _qem_decimate(m, target):
    """Quadric edge collapse (Garland & Heckbert) across all of the model's meshes, for characters with no low
    LODs of their own (a 30,000-triangle Workshop player model down to the PSP's 900). Clustering tears such
    models apart at their UV seams; this keeps each part's shape. Vertices are welded by position inside each
    mesh; each triangle corner keeps its own UV, normal and bone, so only positions move (onto the edge's
    other end). Open edges and UV/normal seams are held by extra planes, mesh borders and rigid bone seams
    never collapse, every disconnected part and rigid bone island keeps its own triangle share, and a
    collapse that would turn a triangle over is refused."""
    import heapq

    import numpy as np

    pos_of = {}
    P = []
    node_mesh = []
    corner_pos = []  # per mesh: its vertices' welded position ids
    for mi, mesh in enumerate(m.meshes):
        ids = []
        for v in mesh.verts:
            key = (mi, round(v[5], 3), round(v[6], 3), round(v[7], 3))
            i = pos_of.get(key)
            if i is None:
                i = pos_of[key] = len(P)
                P.append(v[5:8])
                node_mesh.append(mi)
            ids.append(i)
        corner_pos.append(ids)
    P = np.array(P, float)
    tris = []  # [pa, pb, pc, mesh, (va, vb, vc)]
    tri_area = []
    for mi, mesh in enumerate(m.meshes):
        ids = corner_pos[mi]
        for t in mesh.tris:
            p = [ids[t[0]], ids[t[1]], ids[t[2]]]
            if len(set(p)) == 3:
                tris.append([p[0], p[1], p[2], mi, t])
                pa, pb, pc = P[p[0]], P[p[1]], P[p[2]]
                tri_area.append(0.5 * float(np.linalg.norm(np.cross(pb - pa, pc - pa))))
    if len(tris) <= target:
        return
    n = len(P)
    Q = np.zeros((n, 4, 4))
    vt = [set() for _ in range(n)]
    edge_info = {}  # (a, b) -> [(triangle, corner attr at a, corner attr at b)]

    def corner_attr(mesh, vi):
        v = mesh.verts[vi]
        bone = mesh.bones[vi] if vi < len(mesh.bones) else 0
        return (v[0], v[1], v[2], v[3], v[4], bone)

    def same_corner(x, y):
        return (abs(x[0] - y[0]) < 1e-4 and abs(x[1] - y[1]) < 1e-4
                and x[2] * y[2] + x[3] * y[3] + x[4] * y[4] > 0.999 and x[5] == y[5])

    for ti, (a, b, c, mi, t) in enumerate(tris):
        mesh = m.meshes[mi]
        attrs = [corner_attr(mesh, t[k]) for k in range(3)]
        nrm = np.cross(P[b] - P[a], P[c] - P[a])
        area = np.linalg.norm(nrm)
        if area > 1e-12:
            pl = np.append(nrm / area, -np.dot(nrm / area, P[a]))
            Q[a] += np.outer(pl, pl) * area
            Q[b] += np.outer(pl, pl) * area
            Q[c] += np.outer(pl, pl) * area
        for x in (a, b, c):
            vt[x].add(ti)
        p = (a, b, c)
        for k in range(3):
            ea, eb = p[k], p[(k + 1) % 3]
            if ea < eb:
                key, aa, ab = (ea, eb), attrs[k], attrs[(k + 1) % 3]
            else:
                key, aa, ab = (eb, ea), attrs[(k + 1) % 3], attrs[k]
            edge_info.setdefault(key, []).append((ti, aa, ab))
    # Open edges and UV/normal/bone seams: hold them with a plane through the edge, upright to its
    # triangle, weighted heavily. This keeps texture seams, hard edges and skinning boundaries intact
    # while the rest of the mesh decimates. Edges on a rigid bone seam are locked outright so animated
    # view-model parts stay attached to their own bones. Each lock is kept at both endpoints and moves
    # with the surviving endpoint when a vertex collapses along an ordinary edge.
    locked = [set() for _ in range(n)]
    for (a, b), recs in edge_info.items():
        ts = list(dict.fromkeys(r[0] for r in recs))
        ref_a, ref_b = recs[0][1], recs[0][2]
        bone_seam = (any(ra[5] != rb[5] for _ti, ra, rb in recs)
                     or any(ra[5] != ref_a[5] or rb[5] != ref_b[5] for _ti, ra, rb in recs[1:]))
        if bone_seam:
            locked[a].add(b)
            locked[b].add(a)
        seam = len(ts) == 1 or bone_seam
        if not seam:
            seam = any(not same_corner(ref_a, ra) or not same_corner(ref_b, rb) for _ti, ra, rb in recs[1:])
        if seam:
            t = tris[ts[0]]
            tn = np.cross(P[t[1]] - P[t[0]], P[t[2]] - P[t[0]])
            d = P[b] - P[a]
            side = np.cross(d, tn)
            ln = np.linalg.norm(side)
            if ln > 1e-12:
                side /= ln
                pl = np.append(side, -np.dot(side, P[a]))
                w = np.outer(pl, pl) * float(np.dot(d, d)) * 20.0
                Q[a] += w
                Q[b] += w

    # Every disconnected part and every rigid bone island keeps its own share of the budget, so a
    # wheel, hand, finger or small moving weapon part is not collapsed away while a larger mesh uses
    # up all the triangles. Locked bone seams count as cuts, so each rigid bone part gets a floor.
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for a, b, c, _mi, _t in tris:
        for x, y in ((a, b), (b, c), (c, a)):
            if y not in locked[x]:
                union(x, y)
    comp_of_root = {}
    comp_of_node = [0] * n
    for i in range(n):
        root = find(i)
        comp = comp_of_root.get(root)
        if comp is None:
            comp = comp_of_root[root] = len(comp_of_root)
        comp_of_node[i] = comp
    tri_comp = [comp_of_node[t[0]] for t in tris]
    comp_count = [0] * len(comp_of_root)
    comp_area = [0.0] * len(comp_of_root)
    for ti, comp in enumerate(tri_comp):
        comp_count[comp] += 1
        comp_area[comp] += tri_area[ti]
    # Weight parts by surface area and triangle count together: a small, dense part (the toolgun's
    # spool, screen and wiring) must not take as many triangles as the large body around it.
    comp_weight = [(comp_area[i] * comp_count[i]) ** 0.5 if comp_count[i] > 0 else 0.0
                   for i in range(len(comp_count))]
    # Reserve most of each part's fair share as a floor. A part whose edges cannot collapse further
    # leaves the rest of the budget to the other parts instead of blocking the total budget.
    comp_shares = _split_budget(comp_count, target, comp_weight)
    comp_budget = [min(c, max(1, s * 3 // 4)) if c > 0 else 0 for c, s in zip(comp_count, comp_shares)]
    live_comp = list(comp_count)

    def edge_plan(a, b):
        """(error, best position) for collapsing edge (a, b): an endpoint or the optimal point on it."""
        q = Q[a] + Q[b]
        pa, pb = P[a], P[b]
        ha, hb = np.append(pa, 1.0), np.append(pb, 1.0)
        best_pos = pa
        best_cost = float(ha @ q @ ha)
        cb = float(hb @ q @ hb)
        if cb < best_cost:
            best_pos, best_cost = pb, cb
        A = q[:3, :3]
        if abs(float(np.linalg.det(A))) > 1e-9:
            try:
                x = np.linalg.solve(A, -q[:3, 3])
            except np.linalg.LinAlgError:
                x = None
            if x is not None and np.all(np.isfinite(x)):
                d = pb - pa
                dd = float(np.dot(d, d))
                t = float(np.dot(x - pa, d)) / dd if dd > 1e-16 else 0.0
                x = pa + d * min(1.0, max(0.0, t))  # keep it on the edge
                hx = np.append(x, 1.0)
                cx = float(hx @ q @ hx)
                if cx < best_cost:
                    best_pos, best_cost = x, cx
        return max(0.0, best_cost), best_pos

    heap = []
    for a, b in edge_info:
        c, _x = edge_plan(a, b)
        heapq.heappush(heap, (c, a, b))
    alive_v = [True] * n
    alive_t = [True] * len(tris)
    live = len(tris)

    def flips(u, v, pos):
        for ti in set(vt[u]) | set(vt[v]):
            if not alive_t[ti]:
                continue
            t = tris[ti]
            if u in t[:3] and v in t[:3]:
                continue  # this triangle collapses away
            p = [P[x] for x in t[:3]]
            before = np.cross(p[1] - p[0], p[2] - p[0])
            lb = float(np.linalg.norm(before))
            if lb <= 1e-12:
                continue
            q = [pos if x == u or x == v else P[x] for x in t[:3]]
            after = np.cross(q[1] - q[0], q[2] - q[0])
            la = float(np.linalg.norm(after))
            if la < 1e-9 or float(np.dot(before, after)) < 0.2 * lb * la:
                return True
        return False

    while live > target and heap:
        c, u, v = heapq.heappop(heap)
        if not (alive_v[u] and alive_v[v]) or node_mesh[u] != node_mesh[v] or v in locked[u]:
            continue
        killed = [ti for ti in vt[u] if alive_t[ti] and v in tris[ti][:3]]
        if not killed:
            continue
        comp = comp_of_node[u]
        if live_comp[comp] - len(killed) < comp_budget[comp]:
            continue
        c_now, pos = edge_plan(u, v)
        if abs(c - c_now) > 1e-6 * max(1.0, abs(c)):
            continue  # stale: the quadrics changed since this was queued
        if flips(u, v, pos):
            continue
        for ti in killed:
            alive_t[ti] = False
            live -= 1
            live_comp[comp] -= 1
            for x in tris[ti][:3]:
                vt[x].discard(ti)
        for ti in list(vt[u]):
            if not alive_t[ti]:
                continue
            t = tris[ti]
            for k in range(3):
                if t[k] == u:
                    t[k] = v
            vt[v].add(ti)
        vt[u].clear()
        # Seam locks follow the surviving endpoint, so a later collapse cannot cross a bone seam that
        # moved when its vertex collapsed along an ordinary edge.
        for x in list(locked[u]):
            locked[x].discard(u)
            if x != v:
                locked[x].add(v)
                locked[v].add(x)
        locked[u].clear()
        alive_v[u] = False
        P[v] = pos
        Q[v] += Q[u]
        nbrs = {x for ti in vt[v] if alive_t[ti] for x in tris[ti][:3]} - {v}
        for x in nbrs:
            if alive_v[x]:
                c1, _x1 = edge_plan(x, v)
                heapq.heappush(heap, (c1, x, v))

    # Back into meshes: a vertex per (corner's own vertex, where it now is)
    for mi, mesh in enumerate(m.meshes):
        out_of = {}
        verts, bones, src, out = [], [], [], []
        for ti, t in enumerate(tris):
            if not alive_t[ti] or t[3] != mi:
                continue
            tri = []
            for k in range(3):
                key = (t[4][k], t[k])
                idx = out_of.get(key)
                if idx is None:
                    idx = out_of[key] = len(verts)
                    ov = mesh.verts[t[4][k]]
                    verts.append(tuple(ov[:5]) + tuple(float(x) for x in P[t[k]]))
                    bones.append(mesh.bones[t[4][k]] if t[4][k] < len(mesh.bones) else 0)
                    src.append(mesh.src[t[4][k]] if t[4][k] < len(mesh.src) else -1)
                tri.append(idx)
            out.append(tuple(tri))
        # Drop triangles that became degenerate or duplicate, then remove unused vertices.
        clean = []
        seen = set()
        for a, b, c in out:
            if a == b or b == c or a == c:
                continue
            key = tuple(sorted((a, b, c)))
            if key in seen:
                continue
            pa, pb, pc = verts[a][5:], verts[b][5:], verts[c][5:]
            e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
            e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
            cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
            if cr[0] * cr[0] + cr[1] * cr[1] + cr[2] * cr[2] <= 1e-12:
                continue
            seen.add(key)
            clean.append((a, b, c))
        used = sorted({i for tri in clean for i in tri})
        if len(used) != len(verts) or used != list(range(len(verts))):
            remap = {old: new for new, old in enumerate(used)}
            verts = [verts[i] for i in used]
            bones = [bones[i] for i in used]
            src = [src[i] for i in used]
            clean = [(remap[a], remap[b], remap[c]) for a, b, c in clean]
        mesh.verts, mesh.bones, mesh.tris, mesh.src = verts, bones, clean, src
    m.meshes = [mesh for mesh in m.meshes if mesh.tris]
    m.tris = sum(len(mesh.tris) for mesh in m.meshes)


def _bone_to_model(mdl, bone):
    """The bone's bind pose as (rotation rows, origin) in model space, from its poseToBone matrix."""
    nb, bi = struct.unpack_from("<2i", mdl, 156)
    if not 0 <= bone < nb:
        return None
    m = struct.unpack_from("<12f", mdl, bi + bone * 216 + 96)
    rows = [m[0:4], m[4:8], m[8:12]]
    # poseToBone is orthonormal, so its inverse is the transpose
    rot = [[rows[r][i] for r in range(3)] for i in range(3)]
    org = [-sum(rows[r][i] * rows[r][3] for r in range(3)) for i in range(3)]
    return rot, org


def _project_eyeball(mdl, eo, mesh):
    """Eyes in Source get their iris by a planar projection along the eyeball's forward axis, not from
    the mesh's UVs. This bakes that projection into the UVs, against an "eye:" texture that has the iris
    in its centre half (see MaterialLoader), so the whole front of the eyeball stays inside the texture."""
    bone = struct.unpack_from("<i", mdl, eo + 4)[0]
    org = struct.unpack_from("<3f", mdl, eo + 8)
    up = struct.unpack_from("<3f", mdl, eo + 28)
    fwd = struct.unpack_from("<3f", mdl, eo + 40)
    iris_scale = struct.unpack_from("<f", mdl, eo + 60)[0]
    xf = _bone_to_model(mdl, bone)
    if xf is None or not 0.01 < iris_scale < 100:
        return
    rot, ofs = xf
    tr = lambda v: [sum(rot[i][k] * v[k] for k in range(3)) for i in range(3)]
    org = [a + b for a, b in zip(tr(org), ofs)]
    up, fwd = tr(up), tr(fwd)
    right = [fwd[1] * up[2] - fwd[2] * up[1], fwd[2] * up[0] - fwd[0] * up[2], fwd[0] * up[1] - fwd[1] * up[0]]
    ln = max(1e-6, sum(c * c for c in right) ** 0.5)
    right = [c / ln for c in right]
    up = [right[1] * fwd[2] - right[2] * fwd[1], right[2] * fwd[0] - right[0] * fwd[2], right[0] * fwd[1] - right[1] * fwd[0]]
    # The sign of "forward" isn't reliable in the data; the front is the side away from the head bone
    if sum((org[k] - ofs[k]) * fwd[k] for k in range(3)) < 0:
        fwd = [-c for c in fwd]
    dots = [sum(v[2 + k] * fwd[k] for k in range(3)) for v in mesh.verts]
    s = iris_scale * 0.5  # the iris spans the centre half of the texture
    for i, v in enumerate(mesh.verts):
        d = [v[5 + k] - org[k] for k in range(3)]
        if dots[i] < -0.2:
            u, t = 0.02, 0.02  # back of the eyeball: plain white
        else:
            u = 0.5 - s * sum(d[k] * right[k] for k in range(3))
            t = 0.5 - s * sum(d[k] * up[k] for k in range(3))
            u, t = min(0.98, max(0.02, u)), min(0.98, max(0.02, t))
        mesh.verts[i] = (u, t) + tuple(v[2:])
    mesh.material = "eye:" + mesh.material


def _resolve_material(fs, cdmats, name):
    name = name.replace("\\", "/").lower()
    for cd in cdmats or [""]:
        # Some models store the folder with doubled separators ("models\props_c17\\"), so tidy them up
        cd = re.sub(r"/+", "/", cd.replace("\\", "/").lower()).lstrip("/")
        if cd and not cd.endswith("/"):
            cd += "/"
        path = f"{cd}{name}"
        if fs.read(f"materials/{path}.vmt") is not None:
            return path
    return name


def _fix_winding(m):
    """Makes triangles counter-clockwise seen from outside, to match the world's culling convention.

    Source models wind clockwise. The vertex normals decide, rather than assuming.
    """
    score = 0.0
    for mesh in m.meshes:
        for a, b, c in mesh.tris:
            pa, pb, pc = mesh.verts[a][5:], mesh.verts[b][5:], mesh.verts[c][5:]
            e1 = [pb[k] - pa[k] for k in range(3)]
            e2 = [pc[k] - pa[k] for k in range(3)]
            cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
            n = [mesh.verts[a][2 + k] + mesh.verts[b][2 + k] + mesh.verts[c][2 + k] for k in range(3)]
            score += cr[0] * n[0] + cr[1] * n[1] + cr[2] * n[2]
    if score < 0:
        for mesh in m.meshes:
            mesh.tris = [(a, c, b) for a, b, c in mesh.tris]
