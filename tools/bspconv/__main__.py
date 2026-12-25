import argparse
import collections
import os
import sys

from .bsp import SURF_NODRAW, SURF_SKIP, SURF_SKY, SURF_SKY2D, SURF_HINT, SURF_TRIGGER, Bsp

# Auto-detected from the Steam libraries (see steam.py).  --gmod or GMOD_DIR overrides it.
DEFAULT_GMOD = None


def _caller_path(path):
    """Resolves a relative path typed by the user before the launcher changed into tools/."""
    if not path:
        return path
    caller = os.environ.get("BSPCONV_CWD")
    if caller and not os.path.isabs(path):
        return os.path.normpath(os.path.join(caller, path))
    return path


def _resolve_bsp(path, gmod=None, missing_ok=False):
    from . import steam

    for candidate in (_caller_path(path), path):
        found = steam.resolve_game_file(candidate, gmod=gmod)
        if found:
            return found
    if missing_ok:
        return None
    raise FileNotFoundError(
        f"map not found: {path} (use a full path, or check that your Steam library is where Steam keeps it)")


def _read_map_list(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line:
                yield line


def _map_game(path):
    """The game folder a maps.txt path starts with (``Half-Life 2``, ``GarrysMod``), for skip notes."""
    norm = path.replace("\\", "/")
    lower = norm.lower()
    marker = "/steamapps/common/"
    if marker in lower:
        norm = norm[lower.index(marker) + len(marker):]
    elif os.path.isabs(norm):
        return "(local path)"
    return norm.split("/", 1)[0] if "/" in norm else "(no game folder)"


def _installed_maps(maps_path, gmod=None):
    """(found, skipped) for a maps.txt-style list: [(line, full path)] and {game folder: count}."""
    found, skipped = [], {}
    for line in _read_map_list(maps_path):
        path = _resolve_bsp(line, gmod=gmod, missing_ok=True)
        if path:
            found.append((line, path))
        else:
            game = _map_game(line)
            skipped[game] = skipped.get(game, 0) + 1
    return found, skipped


def _log_skipped(skipped):
    if not skipped:
        return
    detail = ", ".join(f"{game} ({count})" for game, count in skipped.items())
    print(f"skipped {sum(skipped.values())} map(s) from games not installed: {detail}")


def _map_base(bsp):
    from .goldsrc import is_goldsrc

    base = os.path.splitext(os.path.basename(bsp))[0]
    if is_goldsrc(bsp):
        base = "hl1_" + base  # Half-Life's maps share names with Half-Life: Source's
    return base


def _convert_bsp(bsp, gmod, out_dir, tier, base, preset=None):
    from .cache import BuildCache
    from .config import normalize_preset, preset_suffix, preset_targets
    from .convert import convert_map
    from .nav import nav_for_map

    os.makedirs(out_dir, exist_ok=True)
    if preset:
        targets = [normalize_preset(preset)]
    else:
        targets = preset_targets(tier)
    cache = BuildCache(os.path.join(out_dir, ".bspconv-cache.json"))
    for t in targets:
        suffix = preset_suffix(t)
        out = os.path.join(out_dir, f"{base}{suffix}.pmap")
        print(f"{base} [{t}]")
        convert_map(bsp, gmod, out, t, cache=cache)
    print(nav_for_map(bsp, out_dir))


def cmd_info(args):
    b = Bsp(_resolve_bsp(args.bsp))
    print(f"BSP v{b.version} rev {b.revision}")
    print(f"planes {len(b.planes)}  verts {len(b.vertexes)}  edges {len(b.edges)}  faces {len(b.faces)}"
          f"  (hdr faces {len(b.faces_hdr) if b.faces_hdr else 0})")
    print(f"texinfo {len(b.texinfo)}  texdata {len(b.texdata)}  models {len(b.models)}")
    print(f"nodes {len(b.nodes)}  leafs {len(b.leafs)}  clusters {b.num_clusters()}")
    print(f"brushes {len(b.brushes)}  brushsides {len(b.brushsides)}")
    print(f"dispinfo {len(b.dispinfo)}  disp verts {len(b.disp_verts)}")
    print(f"lighting LDR {len(b.lighting)} bytes  HDR {len(b.lighting_hdr)} bytes")

    world = b.models[0]
    skip_flags = SURF_NODRAW | SURF_SKIP | SURF_SKY | SURF_SKY2D | SURF_HINT | SURF_TRIGGER
    drawn = 0
    tris = 0
    disp = 0
    by_tex = collections.Counter()
    for fi in range(world.firstface, world.firstface + world.numfaces):
        f = b.faces[fi]
        ti = b.texinfo[f.texinfo] if f.texinfo >= 0 else None
        if ti is None or ti.flags & skip_flags:
            continue
        name = b.texdata[ti.texdata].name
        if name.lower().startswith("tools/"):
            continue
        drawn += 1
        if f.dispinfo >= 0:
            disp += 1
            power = b.dispinfo[f.dispinfo].power
            tris += 2 * (1 << power) ** 2
        else:
            tris += f.numedges - 2
        by_tex[name] += 1
    print(f"world: {world.numfaces} faces, {drawn} drawable ({disp} displacements), ~{tris} tris before tessellation")
    print(f"world bounds {tuple(round(v) for v in world.mins)} .. {tuple(round(v) for v in world.maxs)}")
    print(f"{len(by_tex)} materials used by world; most common:")
    for name, n in by_tex.most_common(args.top):
        print(f"  {n:5d}  {name}")

    pak = b.pakfile()
    if pak:
        names = pak.namelist()
        print(f"pakfile: {len(names)} files")

    ents = b.entities()
    classes = collections.Counter(e.get("classname", "?") for e in ents)
    print(f"entities: {len(ents)}; " + ", ".join(f"{c} {n}" for c, n in classes.most_common(12)))
    gl = b.game_lumps()
    print("game lumps: " + ", ".join(f"{k} v{v[0]} {len(v[2])}B" for k, v in gl.items()))


def cmd_convert(args):
    if args.bsp and args.maps is not None:
        sys.exit("error: give either a map path or --maps, not both")
    if not args.bsp and args.maps is None:
        sys.exit("error: give a map path, or --maps [LIST]")
    if args.maps is not None:
        found, skipped = _installed_maps(args.maps, args.gmod)
        _log_skipped(skipped)
        if not found:
            print(f"no installed maps in {args.maps}")
            return
        for _line, bsp in found:
            _convert_bsp(bsp, args.gmod, args.out, args.tier, _map_base(bsp), preset=getattr(args, "preset", None))
        return
    bsp = _resolve_bsp(args.bsp, args.gmod)
    _convert_bsp(bsp, args.gmod, args.out, args.tier, _map_base(bsp), preset=getattr(args, "preset", None))


def cmd_maps(args):
    """Check which maps in the list are installed (maps from games you do not have are skipped)."""
    found, skipped = _installed_maps(args.maps, args.gmod)
    if args.installed:
        for line, _bsp in found:
            print(line)
        return
    print(f"{len(found)} installed, {sum(skipped.values())} skipped")
    _log_skipped(skipped)


def cmd_nav(args):
    """NPC navigation graphs for already converted maps (the maps list, or one BSP)."""
    from multiprocessing import Pool

    from .nav import nav_for_map

    if args.bsp:
        paths = [_resolve_bsp(args.bsp)]
    else:
        found, skipped = _installed_maps(args.maps)
        _log_skipped(skipped)
        paths = [path for _line, path in found]
    if not paths:
        return
    with Pool(args.jobs) as pool:
        for msg in pool.starmap(nav_for_map, [(p, args.out) for p in paths]):
            print(msg, flush=True)


def cmd_workshop(args):
    """Maps from the GMod Workshop downloads (workshop.py), then the UI pack for their thumbnails."""
    import os

    from .workshop import run

    run(args.gmod, args.out, args.maps, list_only=args.list, all_maps=args.all, jobs=args.jobs,
        preset=getattr(args, "preset", None))
    if not args.list and not args.no_ui:
        import types

        cmd_ui(types.SimpleNamespace(props="props.txt", npcs="npcs.txt", maps=args.maps,
                                     out=os.path.dirname(os.path.abspath(args.out)), gmod=args.gmod))


def _preset_targets(args, include_ps2=False):
    from .config import normalize_preset, preset_targets

    if getattr(args, "preset", None):
        return [normalize_preset(args.preset)]
    return preset_targets(args.tier, include_ps2=include_ps2)


def cmd_props(args):
    from .cache import BuildCache
    from .config import preset_suffix
    from .props import build_pack, read_prop_list

    from .npcbuild import GAME_DIRS
    from .steam import game_dir
    from .vpk import GameFS

    os.makedirs(args.out, exist_ok=True)
    plist = read_prop_list(args.list)
    cache = BuildCache(os.path.join(args.out, ".bspconv-cache.json"))
    for t in _preset_targets(args):
        suffix = preset_suffix(t)
        print(f"props [{t}]")
        # TF2's weapons (what its mercenaries hold) come from TF2, searched only after GMod's own files
        fs = GameFS(args.gmod, fallback_dirs=[game_dir(d) for d in GAME_DIRS["tf"]])
        build_pack(plist, args.gmod, os.path.join(args.out, f"props{suffix}.ppak"), t, fs=fs, cache=cache)


def cmd_sounds(args):
    from .cache import BuildCache
    from .config import normalize_preset, preset as preset_config, preset_suffix
    from .sounds import build_pack, read_sound_list

    os.makedirs(args.out, exist_ok=True)
    slist = read_sound_list(args.list)
    cache = BuildCache(os.path.join(args.out, ".bspconv-cache.json"))
    if getattr(args, "preset", None):
        targets = [normalize_preset(args.preset)]
    else:
        targets = ["high", "low"] if args.tier == "both" else [args.tier]
    for tier in targets:
        suffix = preset_suffix(tier)
        # Both detail levels use the PSP's full 44.1 kHz output by default.
        rate = int(preset_config(tier).get("sounds_rate", 44100))
        print(f"sounds [{tier}]")
        build_pack(slist, args.gmod, os.path.join(args.out, f"sounds{suffix}.psnd"), rate, cache=cache,
                   preset=tier)


def cmd_npcs(args):
    from .cache import BuildCache
    from .config import preset_suffix
    from .npcbuild import build_npcs, read_npc_list

    os.makedirs(args.out, exist_ok=True)
    nlist = read_npc_list(args.list)
    cache = BuildCache(os.path.join(args.out, ".bspconv-cache.json"))
    for t in _preset_targets(args, include_ps2=True):
        print(f"npcs [{t}]")
        suffix = ".ps2" if t == "ps2" else preset_suffix(t)
        build_npcs(nlist, args.gmod, os.path.join(args.out, f"npcs{suffix}.pnpc"), t, cache=cache)


def cmd_vmodels(args):
    from .cache import BuildCache
    from .vmbuild import build_from_list

    os.makedirs(args.out, exist_ok=True)
    cache = BuildCache(os.path.join(args.out, ".bspconv-cache.json"))
    build_from_list(args.list, args.gmod, args.out, _preset_targets(args), cache=cache)


def cmd_extras(args):
    from .extras import build_extras

    os.makedirs(args.out, exist_ok=True)
    build_extras(args.gmod, args.props, args.out, workers=args.workers)


def cmd_packdata(args):
    from .packdata import compact_data

    compact_data(args.data, dry_run=args.dry_run)


def cmd_storage(args):
    from .packdata import storage_report

    storage_report(args.data)


def cmd_fitdata(args):
    from .fitdata import fit_data

    fit_data(args.data, args.out, int(args.budget_mb * 1024 * 1024), with_extras=args.with_extras)


def cmd_preview(args):
    from . import preview as preview_mod

    try:
        fs = preview_mod._fs_from_steam(args.gmod)
        tier = getattr(args, "preset", None) or args.tier
        meta = preview_mod.preview_viewmodel(fs, args.model, "" if args.no_arms else args.arms,
                                             args.out, tier=tier, skin=args.skin, size=args.size)
    except (OSError, ValueError) as exc:
        sys.exit(f"error: {exc}")
    print(f"{meta['path']}: {meta['width']}x{meta['height']}, "
          f"{len(meta['present'])}/4 poses, {meta['triangles']} tris")
    for label in meta["missing"]:
        print(f"  missing animation: {label}")


def cmd_ui(args):
    from .props import read_prop_list
    from .ui import build_ui

    props = [(m, label) for m, label, _s, flags in read_prop_list(args.props) if not flags & 0x100]
    if os.path.exists(args.npcs):
        from .npcbuild import read_npc_list

        props += [(m, label, o.get("game", ""), int(o.get("skin", "0") or 0)) for m, label, o in read_npc_list(args.npcs)]
    # Thumbnails for the maps that have been converted (as the game names them: hl1_<name> for Half-Life's)
    maps = []
    for name in sorted(os.listdir(os.path.join(args.out, "maps")) if os.path.isdir(os.path.join(args.out, "maps")) else []):
        stem = name.split(".")[0]
        if name.endswith(".pmap") and stem not in maps:
            maps.append(stem)
    from .workshop import thumbnails

    print("ui")
    build_ui(args.gmod, props, maps, os.path.join(args.out, "ui.pak"), thumb_files=thumbnails())


def main(argv=None):
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    # The launcher changes into tools/ for the bundled lists. Relative folders typed on the
    # command line (--data, --out) are relative to the folder where the user ran the command.
    caller = os.environ.get("BSPCONV_CWD")
    if caller:
        path_opts = ("--data", "--out", "-o", "--gmod", "--maps", "--props", "--npcs", "--list")
        fixed = []
        i = 0
        while i < len(raw_argv):
            arg = raw_argv[i]
            if arg in path_opts and i + 1 < len(raw_argv):
                val = raw_argv[i + 1]
                if val and not os.path.isabs(val):
                    val = os.path.join(caller, val)
                fixed += [arg, val]
                i += 2
                continue
            for opt in path_opts:
                if arg.startswith(opt + "="):
                    val = arg[len(opt) + 1:]
                    if val and not os.path.isabs(val):
                        arg = opt + "=" + os.path.join(caller, val)
                    break
            fixed.append(arg)
            i += 1
        raw_argv = fixed

    p = argparse.ArgumentParser(prog="bspconv")
    sub = p.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("info", help="print statistics about a BSP")
    pi.add_argument("bsp")
    pi.add_argument("--top", type=int, default=15)
    pi.set_defaults(func=cmd_info)

    pc = sub.add_parser("convert", help="convert a BSP to .pmap for the PSP")
    pc.add_argument("bsp", nargs="?", help="a map path, or a path relative to steamapps/common")
    pc.add_argument("--maps", nargs="?", const="maps.txt", default=None,
                    help="convert every map in this list that is installed (default: maps.txt); maps from "
                         "games you do not have are skipped")
    pc.add_argument("-o", "--out", default="../psp/data/maps")
    pc.add_argument("--tier", choices=["high", "low", "both"], default="both",
                    help="legacy detail choice (use --preset for Ultra Low/Balanced/High)")
    pc.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                    help="quality preset (overrides --tier)")
    pc.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pc.set_defaults(func=cmd_convert)

    pm = sub.add_parser("maps", help="check which maps in maps.txt are installed")
    pm.add_argument("--maps", default="maps.txt")
    pm.add_argument("--installed", action="store_true", help="print only the installed map paths, one per line")
    pm.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pm.set_defaults(func=cmd_maps)

    pg = sub.add_parser("nav", help="build NPC navigation graphs (.pnav) for converted maps, from their info_nodes")
    pg.add_argument("bsp", nargs="?", help="one map (default: every map in --maps)")
    pg.add_argument("--maps", default="maps.txt")
    pg.add_argument("-o", "--out", default="../psp/data/maps")
    pg.add_argument("--jobs", type=int, default=None, help="maps at once (default: every CPU core)")
    pg.set_defaults(func=cmd_nav)

    pw = sub.add_parser("workshop", help="convert the maps in your GMod Workshop downloads (listed under Workshop)")
    pw.add_argument("--list", action="store_true", help="only list them")
    pw.add_argument("--all", action="store_true", help="convert them all again")
    pw.add_argument("--no-ui", action="store_true", help="leave the UI pack (map thumbnails) for later")
    pw.add_argument("--jobs", type=int, default=1, help="maps at once (big Workshop maps take a lot of memory)")
    pw.add_argument("--maps", default="maps.txt", help="the stock map list (a Workshop map named like one is skipped)")
    pw.add_argument("-o", "--out", default="../psp/data/maps")
    pw.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                    help="quality preset (default: both detail levels)")
    pw.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pw.set_defaults(func=cmd_workshop)

    pp = sub.add_parser("props", help="build the spawnable prop pack from a list of models")
    pp.add_argument("--list", default="props.txt")
    pp.add_argument("-o", "--out", default="../psp/data")
    pp.add_argument("--tier", choices=["high", "low", "both"], default="both")
    pp.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                    help="quality preset (overrides --tier)")
    pp.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pp.set_defaults(func=cmd_props)

    ps = sub.add_parser("sounds", help="build the sound pack from a list of .wav files")
    ps.add_argument("--list", default="sounds.txt")
    ps.add_argument("-o", "--out", default="../psp/data")
    ps.add_argument("--tier", choices=["high", "low", "both"], default="both")
    ps.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                    help="quality preset (overrides --tier)")
    ps.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    ps.set_defaults(func=cmd_sounds)

    pn = sub.add_parser("npcs", help="build the NPC pack (skinned models with baked animations)")
    pn.add_argument("--list", default="npcs.txt")
    pn.add_argument("-o", "--out", default="../psp/data")
    pn.add_argument("--tier", choices=["high", "low", "ps2", "both"], default="both")
    pn.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                    help="quality preset (overrides --tier)")
    pn.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pn.set_defaults(func=cmd_npcs)

    pv = sub.add_parser("vmodels", help="build the animated first-person weapons (props.txt's vm models)")
    pv.add_argument("--list", default="props.txt")
    pv.add_argument("-o", "--out", default="../psp/data")
    pv.add_argument("--tier", choices=["high", "low", "both"], default="both")
    pv.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                    help="quality preset (overrides --tier)")
    pv.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pv.set_defaults(func=cmd_vmodels)

    pvp = sub.add_parser("preview", help="render idle/draw/fire/reload contact sheet for a first-person model")
    pvp.add_argument("model", help="weapon model path inside GMod, e.g. models/weapons/v_pistol.mdl")
    pvp.add_argument("--arms", default="models/weapons/c_arms_citizen.mdl")
    pvp.add_argument("--no-arms", action="store_true", help="preview the weapon without arms")
    pvp.add_argument("-o", "--out", default="viewmodel_preview.png")
    pvp.add_argument("--tier", choices=["ultra-low", "low", "balanced", "high"], default="low")
    pvp.add_argument("--preset", choices=["ultra-low", "low", "balanced", "high"], default=None,
                    help="quality preset (overrides --tier)")
    pvp.add_argument("--skin", type=int, default=0)
    pvp.add_argument("--size", type=int, default=256)
    pvp.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pvp.set_defaults(func=cmd_preview)

    px = sub.add_parser("extras", help="build the extra props (thousands of models from the Source games, loaded on demand)")
    px.add_argument("--props", default="props.txt", help="the core prop list (its models are left out)")
    px.add_argument("-o", "--out", default="../psp/data")
    px.add_argument("--workers", type=int, default=None)
    px.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    px.set_defaults(func=cmd_extras)

    pu = sub.add_parser("ui", help="build the UI pack: fonts, spawn icons, map thumbnails, logo")
    pu.add_argument("--props", default="props.txt")
    pu.add_argument("--maps", default="maps.txt")
    pu.add_argument("--npcs", default="npcs.txt")
    pu.add_argument("-o", "--out", default="../psp/data")
    pu.add_argument("--gmod", default=DEFAULT_GMOD, help="GarrysMod install folder (default: auto-detected)")
    pu.set_defaults(func=cmd_ui)

    pk = sub.add_parser("packdata", help="compress already-converted data in place (saves Memory Stick space)")
    pk.add_argument("--data", default="../psp/data")
    pk.add_argument("--dry-run", action="store_true", help="show what would be saved without writing")
    pk.set_defaults(func=cmd_packdata)

    pst = sub.add_parser("storage", help="show the data's size on the Memory Stick and what compression saved")
    pst.add_argument("--data", default="../psp/data")
    pst.set_defaults(func=cmd_storage)

    pfit = sub.add_parser("fitdata", help="build a playable data folder under a size budget (128 MB by default)")
    pfit.add_argument("--data", default="../psp/data")
    pfit.add_argument("--out", required=True, help="new folder to write (must not exist or be empty)")
    pfit.add_argument("--budget-mb", type=float, default=128.0, help="size limit in MB (default 128)")
    pfit.add_argument("--with-extras", action="store_true", help="include the low-detail extra-prop pack when it fits")
    pfit.set_defaults(func=cmd_fitdata)

    args = p.parse_args(raw_argv)

    # Without the game files every pack comes out empty and would overwrite good data
    if hasattr(args, "gmod"):
        from . import steam

        gmod = args.gmod if args.gmod is not None else steam.gmod_dir()
        gmod = _caller_path(gmod) if args.gmod is not None else gmod
        args.gmod = steam.normalize_gmod(gmod)
        if not args.gmod or not os.path.isdir(os.path.join(args.gmod, "garrysmod")):
            searched = "\n  ".join(steam.libraries())
            shown = args.gmod or "(not found)"
            sys.exit(
                f"GarrysMod not found at {shown}.\n"
                "Install Garry's Mod through Steam, or pass --gmod /path/to/GarrysMod or set GMOD_DIR.\n"
                f"Steam libraries checked:\n  {searched}")
    try:
        args.func(args)
    except FileNotFoundError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    sys.exit(main())
