"""Reader for Valve VPK archives (v1 and v2), the packed asset files that ship with Source games.

The strict VPK parser lives in `source/vpk.py`; this module keeps the public
`Vpk`/`VpkEntry` names and the game search path (`GameFS`).
"""

import os

from .source.vpk import DIR_ARCHIVE, VPK_SIGNATURE, Vpk, VpkEntry, VpkError, read_vpk


def _norm(path):
    return path.replace("\\", "/").lower().lstrip("/")


class GameFS:
    """Search path over loose files, VPKs and an optional BSP pakfile.

    The order roughly follows GMod's: the map's own pakfile first, then garrysmod, then mounted games.
    """

    def __init__(self, gmod_root, extra_dirs=(), fallback_dirs=()):
        """extra_dirs: other game folders (e.g. .../Counter-Strike Source/cstrike) to search first,
        loose files and their *_dir.vpk archives, for maps from games other than GMod.
        fallback_dirs: game folders searched only after GMod's own files (TF2's weapons for the prop pack)."""
        self.loose_roots = []
        self.vpks = []
        self.pak = None  # zipfile.ZipFile from the BSP, set per map

        def add_dir(d):
            if not os.path.isdir(d):
                return
            self.loose_roots.append(d)
            for name in sorted(os.listdir(d)):
                if name.endswith("_dir.vpk"):
                    try:
                        self.vpks.append(Vpk(os.path.join(d, name)))
                    except (OSError, ValueError):
                        pass

        for d in extra_dirs:
            add_dir(d)

        gm = os.path.join(gmod_root, "garrysmod")
        self.loose_roots.append(gm)
        for name in ("garrysmod_dir.vpk", "fallbacks_dir.vpk"):
            p = os.path.join(gm, name)
            if os.path.exists(p):
                self.vpks.append(Vpk(p))
        src = os.path.join(gmod_root, "sourceengine")
        if os.path.isdir(src):
            for name in sorted(os.listdir(src)):
                if name.endswith("_dir.vpk"):
                    self.vpks.append(Vpk(os.path.join(src, name)))
        for d in fallback_dirs:
            add_dir(d)

    def set_pak(self, zipf):
        self.pak = zipf
        self._pak_names = {n.lower(): n for n in zipf.namelist()} if zipf else {}

    def read(self, path):
        key = _norm(path)
        keys = [key]
        # TF2 keeps its weapon models under models/weapons/w_models, while some lists and
        # other games use models/weapons directly. Try both spellings before giving up.
        if key.startswith("models/weapons/w_models/"):
            keys.append("models/weapons/" + key[len("models/weapons/w_models/"):])
        elif key.startswith("models/weapons/"):
            rest = key[len("models/weapons/"):]
            if rest and "/" not in rest:
                keys.append("models/weapons/w_models/" + rest)
        for key in keys:
            if self.pak is not None:
                real = self._pak_names.get(key)
                if real is not None:
                    return self.pak.read(real)
            for root in self.loose_roots:
                p = os.path.join(root, *key.split("/"))
                if os.path.isfile(p):
                    with open(p, "rb") as f:
                        return f.read()
            for v in self.vpks:
                d = v.read(key)
                if d is not None:
                    return d
        return None


__all__ = ["DIR_ARCHIVE", "GameFS", "VPK_SIGNATURE", "Vpk", "VpkEntry", "VpkError", "read_vpk"]
