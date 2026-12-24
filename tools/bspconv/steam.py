"""Where the Steam games are on a normal Ubuntu installation.

Steam keeps the installed games in ``<library>/steamapps/common``.  On Ubuntu the main Steam
folder is usually ``~/.local/share/Steam`` (also linked at ``~/.steam/steam``); extra libraries
are listed in ``steamapps/libraryfolders.vdf``.  Flatpak and Snap installs use their own Steam
data folder, and all of these are checked automatically.

You can override the search with ``GMOD_DIR=/path/to/GarrysMod`` or ``--gmod`` for Garry's Mod,
and with ``STEAM_LIBRARY=/path/to/library`` (or ``STEAM_LIBRARIES``, separated by ``:``) for
other Steam libraries.
"""

import os
import re

# Optional override used by callers or tests.  Leave empty for automatic discovery.
LIBRARIES = []


def _unescape(value):
    return re.sub(r'\\(["\\])', r"\1", value)


def _library_path(value):
    value = os.path.expandvars(os.path.expanduser(value.strip().strip('"')))
    if re.match(r"^[A-Za-z]:[\\/]", value):
        # Steam library path written on Windows (for example in a copied libraryfolders.vdf).
        value = "/mnt/" + value[0].lower() + "/" + value[2:].replace("\\", "/").lstrip("/")
    else:
        value = value.replace("\\", "/")
    return os.path.normpath(value)


def _common_dir(path):
    """``<library>/steamapps/common`` for a Steam root, library root, or common folder."""
    p = _library_path(path)
    base = os.path.basename(p).lower()
    parent = os.path.basename(os.path.dirname(p)).lower()
    if base == "common" and parent == "steamapps":
        return p
    if base == "steamapps":
        return os.path.join(p, "common")
    return os.path.join(p, "steamapps", "common")


def _vdf_library_paths(vdf_path):
    """Library paths from old or new steamapps/libraryfolders.vdf files."""
    try:
        with open(vdf_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    found = [_unescape(m.group(1)) for m in re.finditer(r'"path"\s+"((?:\\.|[^"\\])*)"', text, re.I)]
    # Old format: "1" "/path/to/library"
    for m in re.finditer(r'"\d+"\s+"((?:\\.|[^"\\])*)"', text):
        value = _unescape(m.group(1))
        if os.path.isabs(value) or re.match(r"^[A-Za-z]:[\\/]", value) or value.startswith("~"):
            found.append(value)
    return found


def _dedupe(paths):
    out = []
    seen = set()
    for p in paths:
        if not p:
            continue
        key = os.path.realpath(p) if os.path.exists(p) else os.path.normpath(p)
        if key not in seen:
            seen.add(key)
            out.append(os.path.normpath(p))
    return out


def _native_steam_roots():
    home = os.path.expanduser("~")
    xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    roots = []
    for name in ("STEAM_DIR", "STEAM_ROOT"):
        value = os.environ.get(name)
        if value:
            roots.append(_library_path(value))
    roots += [
        os.path.join(home, ".steam", "steam"),
        os.path.join(home, ".steam", "root"),
        os.path.join(home, ".steam", "debian-installation"),
        os.path.join(xdg_data, "Steam"),
        os.path.join(home, ".local", "share", "Steam"),
        os.path.join(home, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"),
        os.path.join(home, "snap", "steam", "common", ".local", "share", "Steam"),
    ]
    return roots


def libraries():
    """Steam ``steamapps/common`` folders, in search order."""
    if LIBRARIES:
        return _dedupe([_common_dir(p) for p in LIBRARIES])

    commons = []
    for name in ("STEAM_LIBRARY", "STEAM_LIBRARIES", "STEAM_LIBRARY_PATH", "HAMADAS_STEAM_LIBRARIES", "RETCONS_STEAM_LIBRARIES"):
        value = os.environ.get(name)
        if not value:
            continue
        for part in value.split(os.pathsep):
            if part.strip():
                common = _common_dir(part.strip())
                if os.path.isdir(common):
                    commons.append(common)

    for root in _native_steam_roots():
        if not root:
            continue
        common = _common_dir(root)
        if os.path.isdir(common):
            commons.append(common)
        for vdf in (os.path.join(root, "steamapps", "libraryfolders.vdf"),
                    os.path.join(root, "libraryfolders.vdf")):
            for lib in _vdf_library_paths(vdf):
                lib_common = _common_dir(lib)
                if os.path.isdir(lib_common):
                    commons.append(lib_common)

    if not commons:
        home = os.path.expanduser("~")
        xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
        commons = [os.path.join(xdg_data, "Steam", "steamapps", "common")]
    return _dedupe(commons)


def game_dir(rel):
    """The full path of a game folder (``"Team Fortress 2/tf"``) in whichever library has it.

    If no library has it, return the path under the first library so callers' "is it installed"
    checks just fail.
    """
    rel = rel.replace("\\", "/")
    libs = libraries()
    for lib in libs:
        path = os.path.join(lib, *rel.split("/"))
        if os.path.isdir(path):
            return path
    return os.path.join(libs[0], *rel.split("/")) if libs else rel


def normalize_gmod(path):
    """Accepts either the GarrysMod install folder or its inner garrysmod folder."""
    if not path:
        return None
    p = os.path.abspath(os.path.expanduser(os.path.expandvars(str(path))))
    if os.path.isdir(os.path.join(p, "garrysmod")):
        return p
    if os.path.basename(p).lower() == "garrysmod":
        parent = os.path.dirname(p)
        if os.path.isdir(os.path.join(parent, "garrysmod")):
            return parent
    return p


def gmod_dir():
    """The GarrysMod install folder, or None if it cannot be found."""
    env = os.environ.get("GMOD_DIR") or os.environ.get("HAMADAS_GMOD") or os.environ.get("RETCONS_GMOD")
    if env:
        p = normalize_gmod(env)
        if p and os.path.isdir(os.path.join(p, "garrysmod")):
            return p
        return p  # the caller reports the bad --gmod/GMOD_DIR path
    for lib in libraries():
        try:
            names = os.listdir(lib)
        except OSError:
            continue
        for name in names:
            if name.lower() != "garrysmod":
                continue
            p = os.path.join(lib, name)
            if os.path.isdir(os.path.join(p, "garrysmod")):
                return p
    return None


def workshop_dir():
    """Where Steam keeps Garry's Mod's Workshop downloads (app 4000), in GMod's library."""
    libs = libraries()
    gdir = gmod_dir()
    if gdir:
        for lib in libs:
            if os.path.normpath(os.path.dirname(os.path.abspath(gdir))) == os.path.normpath(lib):
                return os.path.normpath(os.path.join(lib, "..", "workshop", "content", "4000"))
        parent = os.path.dirname(os.path.abspath(gdir))
        if os.path.basename(parent).lower() == "common" and os.path.basename(os.path.dirname(parent)).lower() == "steamapps":
            return os.path.normpath(os.path.join(parent, "..", "workshop", "content", "4000"))
    if libs:
        return os.path.normpath(os.path.join(libs[0], "..", "workshop", "content", "4000"))
    return os.path.normpath(os.path.join("workshop", "content", "4000"))


def _ci_file(base, rel):
    """Case-insensitive path lookup, for game folders whose names differ in case on Linux."""
    cur = base
    for part in rel.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            cur = os.path.dirname(cur)
            continue
        nxt = os.path.join(cur, part)
        if os.path.exists(nxt):
            cur = nxt
            continue
        try:
            entries = os.listdir(cur)
        except OSError:
            return None
        match = next((e for e in entries if e.lower() == part.lower()), None)
        if match is None:
            return None
        cur = os.path.join(cur, match)
    return cur if os.path.isfile(cur) else None


def resolve_game_file(path, gmod=None):
    """Finds a map or game file given an absolute path or a library-relative path.

    Relative paths from tools/maps.txt (``Half-Life 2/hl2/maps/...``) are looked up in every
    Steam library.  Old absolute paths that contain ``steamapps/common`` are also mapped to the
    matching local library.  Returns None when nothing exists.
    """
    if not path:
        return None
    raw = str(path).strip().strip('"')
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if os.path.isfile(expanded):
        return os.path.abspath(expanded)
    if os.path.isfile(raw):
        return os.path.abspath(raw)

    norm = raw.replace("\\", "/")
    rels = []
    marker = "/steamapps/common/"
    lower = norm.lower()
    if marker in lower:
        rel = norm[lower.index(marker) + len(marker):]
    elif not os.path.isabs(norm):
        rel = norm
    else:
        rel = None
    if rel:
        rel = rel.lstrip("/")
        if rel.startswith("./"):
            rel = rel[2:]
        rels.append(rel)

    if not rels:
        return None

    bases = list(libraries())
    gdir = normalize_gmod(gmod) if gmod else gmod_dir()
    if gdir:
        bases += [gdir, os.path.join(gdir, "garrysmod"), os.path.dirname(os.path.abspath(gdir))]
        # maps.txt and old paths start with the game folder name (GarrysMod/garrysmod/...).
        # Also try the path without that first folder, so a renamed GarrysMod folder works.
        for rel in list(rels):
            if "/" in rel:
                first, rest = rel.split("/", 1)
                if first.lower() in ("garrysmod", os.path.basename(os.path.abspath(gdir)).lower()):
                    rels.append(rest)
    bases = _dedupe(bases)
    for base in bases:
        for rel in rels:
            path2 = os.path.join(base, *rel.split("/"))
            if os.path.isfile(path2):
                return os.path.normpath(path2)
            hit = _ci_file(base, rel)
            if hit:
                return os.path.normpath(hit)
    return None
