"""BSP -> .pmap conversion: geometry, baked lighting, textures, PVS-culled batches and BSP tree."""

import math
import os
import re
import struct
import time
from collections import defaultdict

from . import entities, staticprops
from .bsp import (SURF_HINT, SURF_NODRAW, SURF_SKIP, SURF_SKY, SURF_SKY2D, SURF_TRIGGER, Bsp)
from .collision import build_collision, leaves_touching_box
from .collision import model_brushes as entities_model_brushes
from .geometry import decode_lighting
from .map.pvs import (build_pvs, code_rows, expected_visible_batches, spatial_pvs_map,
                      verify_pvs_rows)
from .map.textures import pack_map_textures, pack_skybox, tex_record_data
from .map.validate import BspValidationError, validate_bsp, validate_goldsrc_bytes, validate_source_bytes
from .map.world import (MAX_BATCH_VERTS, Batch, WorldBatches, build_face_mesh, collect_face_clusters,
                        mesh_clusters, pack_batch)
from .cache import BuildCache
from .config import PRESETS, PRESET_ORDER, map_tiers
from .materials import MaterialLoader
from .pakpack import size_change
from .pmap import PmapWriter
from .report import BuildReport, manifest_path, sha256_file
from .vpk import GameFS

TIERS = map_tiers()

# Half-Life: Source keeps the original game's textures: 8-bit, nearly all 256 or smaller, so they fit the
# paletted format exactly and a whole map's worth is only 1-4MB. Maps from these games keep them at
# full size (up to 512, on the PS2 256) instead of the tier's usual limit.
FULL_RES_GAMES = {"hl1", "hl1mp", "valve", "gearbox", "bshift"}
FULL_RES_TEX = {name: PRESETS[name]["map"]["full_tex"] for name in PRESET_ORDER}
FULL_RES_PROP_TEX = {name: PRESETS[name]["map"]["full_prop_tex"] for name in PRESET_ORDER}

SKIP_SURF = SURF_NODRAW | SURF_SKIP | SURF_SKY | SURF_SKY2D | SURF_HINT | SURF_TRIGGER
# GMod / HL2 spawn points first, then HL2DM, CS:S and TF2 team spawns
SPAWN_CLASSES = ("info_player_start", "info_player_deathmatch", "info_player_combine", "info_player_rebel",
                 "info_player_counterterrorist", "info_player_terrorist", "info_player_teamspawn")


def _gamma_abgr(rgb_linear, alpha=255):
    c = [min(255, int((max(0.0, v) ** (1 / 2.2)) * 255 + 0.5)) for v in rgb_linear]
    return (alpha << 24) | (c[2] << 16) | (c[1] << 8) | c[0]


def _parse_vec(s, default=(0.0, 0.0, 0.0)):
    try:
        v = [float(x) for x in s.split()]
        return tuple(v[:3]) if len(v) >= 3 else default
    except (AttributeError, ValueError):
        return default


def content_dirs_for(bsp_path):
    """For maps from other Source games (.../<game>/<mod>/maps/x.bsp): that mod's folder and the
    game's hl2 folder, so its own materials and models are found before GMod's."""
    d = os.path.dirname(os.path.abspath(bsp_path))
    if os.path.basename(d).lower() != "maps":
        return []
    mod = os.path.dirname(d)
    if os.path.basename(mod).lower() == "garrysmod":
        return []
    out = [mod]
    root = os.path.dirname(mod)
    # The game's gameinfo.txt lists what else it mounts: HL:S Deathmatch, for one, takes most of its
    # textures from the Half-Life: Source folder (hl1) next to it, not from hl1mp
    for folder in _gameinfo_folders(os.path.join(mod, "gameinfo.txt")):
        p = os.path.join(root, folder)
        if os.path.isdir(p) and p not in out:
            out.append(p)
    hl2 = os.path.join(root, "hl2")
    if os.path.isdir(hl2) and hl2 not in out:
        out.append(hl2)
    return out


def _gameinfo_folders(path):
    """Game folders named in a gameinfo.txt's SearchPaths ("game+mod hl1/hl1_pak.vpk" -> "hl1"), in order."""
    try:
        with open(path, encoding="latin-1") as f:
            text = f.read()
    except OSError:
        return []
    out = []
    for m in re.finditer(r"^\s*game[\w+]*\s+\"?([^\s\"]+)", text, re.MULTILINE | re.IGNORECASE):
        value = re.sub(r"\|[^|]*\|", "", m.group(1)).replace("\\", "/").strip("/")
        folder = value.split("/")[0]
        if folder and folder not in out:
            out.append(folder)
    return out


def game_folder(bsp_path):
    """The game folder a map is in (".../hl1mp/maps/crossfire.bsp" -> "hl1mp"), lower case, or ""."""
    d = os.path.dirname(os.path.abspath(bsp_path))
    return os.path.basename(os.path.dirname(d)).lower() if os.path.basename(d).lower() == "maps" else ""


def open_bsp(path):
    """A validated Source map, or a Half-Life one dressed up as one (goldsrc.py)."""
    from .goldsrc import GoldSrcBsp, is_goldsrc

    with open(path, "rb") as f:
        raw = f.read()
    goldsrc = is_goldsrc(path)
    if goldsrc:
        validate_goldsrc_bytes(raw, path)
    else:
        validate_source_bytes(raw, path)
    try:
        bsp = GoldSrcBsp(path) if goldsrc else Bsp(path)
    except BspValidationError:
        raise
    except (struct.error, IndexError, ValueError) as exc:
        raise BspValidationError(f"{path}: {exc}") from exc
    validate_bsp(bsp, path)
    return bsp


def convert_map(bsp_path, gmod_root, out_path, tier_name, log=print, content_dirs=None, fallback_dirs=(),
                report=None, cache=None):
    """content_dirs: folders searched before GMod's own files (default: the map's game, content_dirs_for);
    fallback_dirs: after them (a Workshop map's mounted games, workshop.py).

    A manifest is written beside the .pmap. When `cache` is given, unchanged inputs skip the build."""
    tier = dict(TIERS[tier_name])
    pack_path = out_path[: -len(".pmap")] + ".ppak" if out_path.endswith(".pmap") else out_path + ".ppak"
    fingerprint = None
    cache_key = None
    if cache is not None:
        cache_key = f"map:{os.path.abspath(bsp_path)}:{tier_name}"
        resolved_dirs = content_dirs_for(bsp_path) if content_dirs is None else content_dirs
        fingerprint = cache.fingerprint([
            cache.file_fingerprint([bsp_path]), tier_name, repr(sorted(tier.items())), game_folder(bsp_path),
            repr(list(resolved_dirs)), repr(list(fallback_dirs)),
        ])
        hit = cache.should_skip(cache_key, fingerprint)
        if hit is not None:
            log(f"  cached {out_path}")
            return hit.get("raw_size") or os.path.getsize(out_path)
    own_report = report is None
    if own_report:
        report = BuildReport("map", preset=tier_name, output=out_path, command="convert")
    prop_tex = None
    if game_folder(bsp_path) in FULL_RES_GAMES:
        tier["tex"] = FULL_RES_TEX[tier_name]
        prop_tex = FULL_RES_PROP_TEX[tier_name]
        log(f"  full-resolution textures (up to {tier['tex']})")
    t0 = time.time()
    bsp = open_bsp(bsp_path)
    fs = GameFS(gmod_root, content_dirs_for(bsp_path) if content_dirs is None else content_dirs, fallback_dirs)
    fs.set_pak(bsp.pakfile())
    # Half-Life maps bring their own textures (.wad); Source maps use .vmt/.vtf
    mats = bsp.material_loader() if hasattr(bsp, "material_loader") else MaterialLoader(fs, log=log)

    if bsp.lighting:
        faces, lighting = bsp.faces, decode_lighting(bsp.lighting)
    else:
        faces, lighting = (bsp.faces_hdr or bsp.faces), decode_lighting(bsp.lighting_hdr)

    face_clusters = collect_face_clusters(bsp)

    # World faces, plus faces of static brush entities (func_brush, ...) placed at their origin.
    # Moving entities (doors, buttons, fans) get batches of their own in local space.
    ents = bsp.entities()
    moving, static_ents, triggers = entities.classify(bsp)
    moving_slot = {mi: i for i, (_e, mi) in enumerate(moving)}
    skip_models = {mi for _e, mi in triggers}
    jobs = [(0, (0.0, 0.0, 0.0))]
    for e in ents:
        idx = entities.model_index(e)
        if (0 < idx < len(bsp.models) and idx not in skip_models and not e.get("classname", "").startswith("trigger_")
                and not entities.starts_off(e) and e.get("classname") not in entities.HIDDEN):
            jobs.append((idx, (0.0, 0.0, 0.0) if idx in moving_slot else _parse_vec(e.get("origin", ""))))

    wb = WorldBatches(tier["cell"])

    for model_idx, offset in jobs:
        model = bsp.models[model_idx]
        ent_slot = moving_slot.get(model_idx)
        for fi in range(model.firstface, model.firstface + model.numfaces):
            f = faces[fi]
            if f.texinfo < 0:
                continue
            ti = bsp.texinfo[f.texinfo]
            if ti.flags & SKIP_SURF:
                continue
            td = bsp.texdata[ti.texdata]
            name = td.name
            lname = name.lower()
            if lname.startswith("tools/"):
                continue
            mat = mats.get(name, requester=bsp_path)

            if f.dispinfo >= 0:
                wb.stats["disp"] += 1
            mesh = build_face_mesh(bsp, f, lighting, tier, offset)
            if not mesh.tris:
                continue
            wb.stats["faces"] += 1
            clusters = mesh_clusters(bsp, fi, model_idx, mesh, face_clusters)
            mi = wb.material(name, mat, td)
            wb.add_face(mesh, fi, model_idx, mi, clusters, ent_slot)

    log(f"  {wb.stats['faces']} faces ({wb.stats['disp']} displacements) -> {wb.stats['tris']} triangles, "
        f"{len(wb.batches)} batches, {len(wb.mat_list)} materials  [{time.time() - t0:.1f}s]")

    # Textures and 2D skybox
    tex_records, txdt, mat_flags, _missing = pack_map_textures(mats, wb.mat_list, tier, bsp_path, log)
    sky_first, sky_horizon = pack_skybox(mats, ents, bsp_path, tier, log, tex_records, txdt)

    # Batches sorted so the PSP switches texture as rarely as possible; translucent last.
    blist = wb.sorted_batches(mat_flags)
    ent_batches = wb.ent_batches
    vert_data = bytearray()
    idx_data = bytearray()
    batch_data = bytearray()
    nverts = nidx = 0
    lstyle_records = []  # (vertex index, base colour, style, dr, dg, db)

    def emit_batch(b):
        """Packs one batch using the converter's shared vertex dedup and triangle cleanup."""
        nonlocal nverts, nidx
        rec, vb, ib, sr = pack_batch(b, mat_flags[b.mat], nverts, nidx)
        for li, col, style, dr, dg, db in sr:
            lstyle_records.append((nverts + li, col, style, dr, dg, db))
        vert_data.extend(vb)
        idx_data.extend(ib)
        nverts += len(vb) // 16
        nidx += len(ib) // 2
        return rec

    pvs_bit = spatial_pvs_map(blist)
    for b in blist:
        batch_data += emit_batch(b)

    # Moving entities' batches follow the world's in the same vertex and index arrays
    ebatch_data = bytearray()
    ent_batch_ranges = {}
    neb = 0
    for slot in range(len(moving)):
        first = neb
        for mi_, b in sorted(ent_batches.get(slot, {}).items()):
            ebatch_data += emit_batch(b)
            neb += 1
        ent_batch_ranges[slot] = (first, neb - first)

    # Static props and physics props placed in the map: their own model pack next to the map
    mprops = staticprops.collect(bsp, fs, pack_path, tier_name, log, tex_size=prop_tex)
    # Solid props collide as their .phy's convex pieces (so a door frame leaves its doorway open),
    # or as a box when the model has none
    prop_boxes = []
    prop_hulls = []
    # Props that move with an entity: HL2's model doors (prop_door_rotating, each becoming a swinging
    # door entity of its own; locked ones stay shut until the map unlocks them) and props parented to a
    # brush door, like TF2's sliding spawn doors. They collide through their entity, not the world.
    prop_doors = []  # (statics index, entity)
    attach = {}      # statics index -> entity index (moving entities come first, then prop doors)
    moving_by_name = {}
    for i, (e, _mi) in enumerate(moving):
        moving_by_name.setdefault(e.get("targetname", "").lower(), i)
    moving_by_name.pop("", None)
    if mprops:
        for si, e in sorted(mprops.dynamic.items()):
            li = mprops.statics[si][0]
            if e.get("classname") == "prop_door_rotating" and li in mprops.bounds:
                attach[si] = len(moving) + len(prop_doors)
                prop_doors.append((si, e))
            elif e.get("parentname", "").lower() in moving_by_name:
                attach[si] = moving_by_name[e["parentname"].lower()]
    if mprops:
        hull_cache = {}
        for si, (li, o, axes, solid, _fade, path) in enumerate(mprops.statics):
            if solid and li in mprops.bounds and si not in attach:
                box = staticprops.static_collision_box(mprops.bounds[li], path)
                if not box:
                    continue
                pieces = staticprops.static_collision_pieces(fs, path, hull_cache)
                if pieces:
                    prop_hulls.append((axes, o, pieces))
                else:
                    prop_boxes.append((axes, o, box[0], box[1]))

    # Per-cluster visibility as bitsets over batches
    pvs = build_pvs(bsp, blist, pvs_bit)
    num_clusters = pvs.num_clusters
    row_words = pvs.row_words
    pvs_data = pvs.data
    vis_counts = pvs.counts
    try:
        verify_pvs_rows(pvs.coded, pvs.row_bytes, num_clusters, pvs_bit,
                        expected_visible_batches(bsp, blist))
    except ValueError as exc:
        raise BspValidationError(f"{bsp_path}: PVS verification failed: {exc}") from exc
    if vis_counts:
        log(f"  PVS: {num_clusters} clusters, visible batches avg {sum(vis_counts) / len(vis_counts):.0f}"
            f" max {max(vis_counts)} of {len(blist)}")
        log(f"  PVS check: {num_clusters} cluster rows match source visibility")

    # Static props: per-cluster visibility bitsets too
    sprp_data = b""
    spvs_data = bytearray()
    sprp_words = 0
    if mprops and mprops.statics:
        sprp_data = staticprops.pack_statics(mprops, attach)
        sprp_words = (len(mprops.statics) + 31) // 32
        cluster_props = defaultdict(list)
        for pi, (li, o, (ax, ay, az), _s, _f, _p) in enumerate(mprops.statics):
            mn, mx = mprops.bounds.get(li, ((-16, -16, -16), (16, 16, 16)))
            lc = [(mn[k] + mx[k]) / 2 for k in range(3)]
            half = [(mx[k] - mn[k]) / 2 for k in range(3)]
            c = [o[k] + ax[k] * lc[0] + ay[k] * lc[1] + az[k] * lc[2] for k in range(3)]
            ext = [abs(ax[k]) * half[0] + abs(ay[k]) * half[1] + abs(az[k]) * half[2] for k in range(3)]
            leaves = []
            leaves_touching_box(bsp, bsp.models[0].headnode, [c[k] - ext[k] for k in range(3)],
                                [c[k] + ext[k] for k in range(3)], leaves)
            for cl in {bsp.leafs[l].cluster for l in leaves if bsp.leafs[l].cluster >= 0}:
                cluster_props[cl].append(pi)
        for c in range(num_clusters):
            row = [0] * sprp_words
            for vc in bsp.cluster_pvs(c) or set():
                for pi in cluster_props.get(vc, ()):
                    row[pi >> 5] |= 1 << (pi & 31)
            spvs_data += struct.pack(f"<{sprp_words}I", *row)

    # Collision: map brushes, displacement prisms, static brush entities and solid static props
    static_list = [(mi, _parse_vec(e.get("origin", ""))) for e, mi in static_ents]
    door_boxes = [(mprops.statics[si][2],) + tuple(mprops.bounds[mprops.statics[si][0]]) for si, _e in prop_doors]
    cd = build_collision(bsp, faces, min(2, tier["disp_power"]), static_list, prop_boxes, prop_hulls, door_boxes)
    log(f"  collision: {len(cd.brushes)} brushes ({cd.disp_tris} from displacements, "
        f"{cd.static_ent_brushes} from brush entities, {len(prop_boxes)} prop boxes, {len(prop_hulls)} prop hulls"
        f" in {cd.prop_hull_pieces} pieces), {len(cd.planes)} planes")

    # Entities: moving ones and triggers, with their outputs
    ent_records = []
    # Named lights with a switchable style (vrad gives them style >= 32) can be turned on and off by outputs
    light_ents = [e for e in ents if e.get("classname", "").startswith("light") and e.get("targetname")
                  and int(float(e.get("style", "0") or 0)) >= 32]
    ent_list = ([(e, mi, "moving") for e, mi in moving] + [(e, k, "propdoor") for k, (_si, e) in enumerate(prop_doors)]
                + [(e, mi, "trigger") for e, mi in triggers] + [(e, None, "light") for e in light_ents])
    names_to_index = defaultdict(list)
    for i, (e, _mi, _k) in enumerate(ent_list):
        tn = e.get("targetname", "").lower()
        if tn:
            names_to_index[tn].append(i)
    ebrush_list = []
    outputs = []
    for i, (e, mi, kind) in enumerate(ent_list):
        origin = _parse_vec(e.get("origin", ""))
        flags = int(float(e.get("spawnflags", "0") or 0))
        if kind == "light":
            ent_records.append({
                "type": entities.ENT_LIGHT, "flags": flags, "name": e.get("targetname", ""), "origin": origin,
                "axis": (0.0, 0.0, 0.0), "distance": float(e.get("style", "0")), "speed": 0.0, "wait": -1.0,
                "solid": 0, "mins": (0.0, 0.0, 0.0), "maxs": (0.0, 0.0, 0.0), "first_batch": 0, "num_batches": 0,
                "first_brush": 0, "num_brushes": 0, "first_output": len(outputs), "num_outputs": 0})
            continue
        if kind == "propdoor":
            # Swings about its model's origin (the hinge) on the world Z axis; Use opens and closes it
            si = prop_doors[mi][0]
            li, o, (ax, ay, az) = mprops.statics[si][:3]
            bmin, bmax = mprops.bounds[li]
            corners = [tuple(ax[k] * x + ay[k] * y + az[k] * z for k in range(3))
                       for x in (bmin[0], bmax[0]) for y in (bmin[1], bmax[1]) for z in (bmin[2], bmax[2])]
            dflags = 256 | (flags & 4096) | (1 if e.get("spawnpos", "0").strip() not in ("", "0") else 0)
            if flags & entities.SF_DOOR_LOCKED:
                dflags |= entities.ENT_LOCKED
            outs = entities.resolve_outputs(e, names_to_index)
            ent_records.append({
                "type": entities.ENT_DOOR_ROTATING, "flags": dflags, "name": e.get("targetname", ""), "origin": o,
                "axis": (0.0, 0.0, 1.0), "distance": float(e.get("distance", "90") or 90),
                "speed": float(e.get("speed", "100") or 100), "wait": float(e.get("returndelay", "-1") or -1),
                "solid": 1, "mins": tuple(min(c[k] for c in corners) for k in range(3)),
                "maxs": tuple(max(c[k] for c in corners) for k in range(3)), "first_batch": 0, "num_batches": 0,
                "first_brush": len(ebrush_list), "num_brushes": 1,
                "first_output": len(outputs), "num_outputs": len(outs)})
            ebrush_list.append(cd.ent_box_brushes[mi])
            outputs.extend(outs)
            continue
        md = bsp.models[mi]
        if kind == "moving":
            etype, axis, dist, speed, wait = entities.entity_params(e, bsp, mi)
            fb, nbt = ent_batch_ranges.get(i, (0, 0))
        else:
            etype, axis, dist, speed, wait = entities.ENT_TRIGGER, (0.0, 0.0, 1.0), 0.0, 0.0, -1.0
            fb, nbt = 0, 0
            if e.get("classname") == "trigger_once":
                flags |= 0x80000000
        if kind == "moving" and etype in (entities.ENT_DOOR, entities.ENT_DOOR_ROTATING) and flags & entities.SF_DOOR_LOCKED:
            flags |= entities.ENT_LOCKED
        first_brush = len(ebrush_list)
        if kind == "moving":
            for b in entities_model_brushes(bsp, mi):
                nb = cd.remap.get(b)
                if nb is not None:
                    ebrush_list.append(nb)
        outs = entities.resolve_outputs(e, names_to_index)
        ent_records.append({
            "type": etype, "flags": flags, "name": e.get("targetname", ""), "origin": origin, "axis": axis,
            "distance": dist, "speed": speed, "wait": wait,
            "solid": 0 if kind == "trigger" or e.get("_nonsolid") else 1,
            "mins": md.mins, "maxs": md.maxs, "first_batch": fb, "num_batches": nbt,
            "first_brush": first_brush, "num_brushes": len(ebrush_list) - first_brush,
            "first_output": len(outputs), "num_outputs": len(outs)})
        outputs.extend(outs)
    ents_data, outs_data = entities.pack_entities(ent_records, outputs)
    if ent_records:
        kinds = defaultdict(int)
        for r in ent_records:
            kinds[r["type"]] += 1
        log(f"  entities: {dict(kinds)} (1 door, 2 rotating door, 3 button, 4 rotating, 5 trigger, 6 light), "
            f"{len(outputs)} outputs")

    # Light styles: per-vertex deltas, plus the flicker pattern of each style
    lstyle_records.sort(key=lambda r: r[0])
    lsty_data = b"".join(struct.pack("<IIH3h", v, col, s, dr, dg, db) for v, col, s, dr, dg, db in lstyle_records)
    patterns = list(entities.DEFAULT_STYLE_PATTERNS) + [""] * (64 - len(entities.DEFAULT_STYLE_PATTERNS))
    for e in ents:
        if e.get("classname", "").startswith("light") and e.get("pattern"):
            s = int(float(e.get("style", "0") or 0))
            if 0 < s < 64:
                patterns[s] = e["pattern"][:63]
    lstp_data = b"".join(struct.pack("<64s", p.encode("latin-1")[:63]) for p in patterns)
    if lstyle_records:
        log(f"  light styles: {len(lstyle_records)} vertex deltas, styles "
            f"{sorted({r[2] for r in lstyle_records})}")
    plane_data = b"".join(struct.pack("<4f", *p) for p in cd.planes)
    brush_data = b"".join(struct.pack("<3I", *b) for b in cd.brushes)
    side_data = struct.pack(f"<{len(cd.sides)}I", *cd.sides)
    node_data = b"".join(struct.pack("<3i", n.planenum, *n.children) for n in bsp.nodes)

    ambient = bsp.leaf_ambient()
    leafbrush_list = []
    leaf_data = bytearray()
    default_amb = (0.3, 0.3, 0.3)
    for li, l in enumerate(bsp.leafs):
        lb = cd.leaf_brushes[li]
        amb = ambient[li] or default_amb
        leaf_data += struct.pack("<iIIIII", l.cluster, l.contents & 0xFFFFFFFF, len(leafbrush_list), len(lb),
                                 _gamma_abgr(amb), 0)
        leafbrush_list.extend(lb)
    leafbrush_data = struct.pack(f"<{len(leafbrush_list)}I", *leafbrush_list)

    spawns = []
    fog = skypaint = sunlight = None
    for e in ents:
        cls = e.get("classname", "")
        if cls in SPAWN_CLASSES and e.get("StartDisabled", "0") != "1":
            o =_parse_vec(e.get("origin", ""))
            ang = _parse_vec(e.get("angles", ""))
            spawns.append((SPAWN_CLASSES.index(cls), struct.pack("<4f", o[0], o[1], o[2] + 1.0, ang[1])))
        elif cls == "env_fog_controller" and fog is None:
            fog = e
        elif cls == "env_skypaint" and skypaint is None:
            skypaint = e
        elif cls == "light_environment" and sunlight is None:
            sunlight = e
    spawns = [s for _rank, s in sorted(spawns, key=lambda r: r[0])]
    if not spawns:
        spawns.append(struct.pack("<4f", 0.0, 0.0, 1.0, 0.0))

    sky_top = (0.2, 0.5, 1.0)
    sky_bottom = (0.8, 1.0, 1.0)
    if skypaint is not None:
        sky_top = _parse_vec(skypaint.get("topcolor", ""), sky_top)
        sky_bottom = _parse_vec(skypaint.get("bottomcolor", ""), sky_bottom)
    if sky_horizon is not None and skypaint is None:
        sky_bottom = sky_top = sky_horizon
    fog_col = sky_bottom
    fog_end = tier["fog_end"]
    fog_start = fog_end * 0.4
    if fog is not None and fog.get("fogenable", "1") != "0":
        col = _parse_vec(fog.get("fogcolor", ""), None)
        if col and skypaint is None:
            fog_col = tuple(c / 255.0 for c in col)
        try:
            fog_end = min(fog_end, float(fog.get("fogend", fog_end)))
            fog_start = min(fog_end * 0.9, float(fog.get("fogstart", fog_start)))
        except ValueError:
            pass

    # Sun: light_environment pitch is the light's downward angle (-90 = straight down)
    sun_dir = (0.4, 0.3, 0.866)
    sun_col = (0.9, 0.85, 0.75)
    amb_col = (0.35, 0.38, 0.45)
    if sunlight is not None:
        ang = _parse_vec(sunlight.get("angles", ""))
        try:
            pitch = float(sunlight.get("pitch", ang[0]))
        except ValueError:
            pitch = ang[0]
        p, y = math.radians(pitch), math.radians(ang[1])
        sun_dir = (-math.cos(p) * math.cos(y), -math.cos(p) * math.sin(y), -math.sin(p))
        lt = _parse_vec(sunlight.get("_light", ""), None)
        if lt:
            sun_col = tuple(min(1.0, c / 255.0) for c in lt)
        am = _parse_vec(sunlight.get("_ambient", ""), None)
        if am:
            amb_col = tuple(min(1.0, c / 255.0) for c in am)

    def rgb_abgr(c):
        c = [min(255, max(0, int(v * 255 + 0.5))) for v in c]
        return 0xFF000000 | (c[2] << 16) | (c[1] << 8) | c[0]

    world = bsp.models[0]
    w = PmapWriter()
    w.add("INFO", struct.pack("<4I2f6f2I3f2I5I", tier["id"], row_words, rgb_abgr(sky_bottom), rgb_abgr(fog_col),
                              fog_start, fog_end, *world.mins, *world.maxs, rgb_abgr(sky_top),
                              rgb_abgr(sky_bottom), *sun_dir, rgb_abgr(sun_col), rgb_abgr(amb_col),
                              sprp_words, 0, 0, 0, 0), 1)
    w.add("SPWN", b"".join(spawns), len(spawns))
    w.add("TEXS", bytes(32 * len(tex_records)), len(tex_records))
    w.add("TXDT", txdt, len(txdt))
    w.add("VERT", vert_data, nverts)
    w.add("INDX", idx_data, nidx)
    w.add("BTCH", batch_data, len(blist))
    w.add("PLAN", plane_data, len(cd.planes))
    w.add("NODE", node_data, len(bsp.nodes))
    w.add("LEAF", leaf_data, len(bsp.leafs))
    w.add("PVSZ", code_rows(pvs_data, row_words * 4, num_clusters), num_clusters)
    w.add("PVSM", struct.pack(f"<{len(blist)}I", *pvs_bit) if pvs_bit else b"", len(blist))
    w.add("BRSH", brush_data, len(cd.brushes))
    w.add("BSID", side_data, len(cd.sides))
    w.add("LBRS", leafbrush_data, len(leafbrush_list))
    w.add("ENTS", ents_data, len(ent_records))
    w.add("EBAT", ebatch_data, neb)
    w.add("EBRL", struct.pack(f"<{len(ebrush_list)}I", *ebrush_list), len(ebrush_list))
    w.add("EOUT", outs_data, len(outputs))
    w.add("SPRP", sprp_data, len(mprops.statics) if mprops else 0)
    w.add("SPVZ", code_rows(spvs_data, sprp_words * 4, num_clusters) if sprp_words else b"", num_clusters if sprp_words else 0)
    w.add("PHYS", staticprops.pack_physics(mprops) if mprops else b"", len(mprops.physics) if mprops else 0)
    w.add("LSTY", lsty_data, len(lstyle_records))
    w.add("LSTP", lstp_data, 64)
    w.add("SKYT", struct.pack("<i", sky_first), 1)

    w.replace("TEXS", tex_record_data(w, tex_records))

    w.write(out_path)
    log(f"  wrote {out_path}: {size_change(w.raw_size, w.stored_size)}  (verts {nverts}, tris {nidx // 3})"
        f"  [{time.time() - t0:.1f}s]")
    if own_report:
        warnings = []
        tex_report = getattr(mats, "report", None)
        if tex_report is not None:
            warnings = [f"{issue.kind}: {issue.message}" for issue in tex_report.issues]
        try:
            source_hash = sha256_file(bsp_path)
            original_bytes = os.path.getsize(bsp_path)
        except OSError:
            source_hash, original_bytes = None, 0
        report.add(bsp_path, original_bytes=original_bytes, converted_bytes=w.stored_size,
                   hash=source_hash, lod=tier_name, triangles=nidx // 3, warnings=warnings,
                   output=out_path, vertices=nverts, batches=len(blist), materials=len(tex_records))
        report.write()
        report.log_summary(log)
    if cache is not None:
        outputs = [out_path, manifest_path(out_path)] + ([pack_path] if os.path.isfile(pack_path) else [])
        cache.record(cache_key, fingerprint, outputs, raw_size=w.raw_size)
    return w.raw_size
