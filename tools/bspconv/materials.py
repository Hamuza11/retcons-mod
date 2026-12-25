"""Resolves material names to base textures and render flags by reading VMT files.

One loader resolves VMT patches, reads the strict VMT/VTF readers, caches decoded
textures by content hash, and records every missing or bad material and texture
with the model or map that asked for it.
"""

import re

from PIL import Image

from .source.vmt import SourceFormatError, parse_keyvalues, read_vmt
from .source.vtf import Vtf
from .texture.loader import TextureCache, TextureReport


class Material:
    def __init__(self, name):
        self.name = name
        self.shader = ""
        self.base_texture = None  # path under materials/, no extension
        self.alphatest = False
        self.translucent = False
        self.nocull = False
        self.water = False
        self.tint = None         # (r, g, b) multipliers 0..1 from $color / $color2
        self.alpha = 1.0         # alpha multiplier from $alpha
        self.params = {}
        self.error = None        # why the material could not be resolved


def _truthy(v):
    try:
        return float(v) != 0.0
    except (TypeError, ValueError):
        return False


def _parse_color(value):
    if not isinstance(value, str):
        return None
    nums = []
    for tok in re.split(r"[\s{}\[\],]+", value.strip()):
        try:
            nums.append(float(tok))
        except ValueError:
            pass
    if len(nums) < 3:
        return None
    rgb = nums[:3]
    if max(rgb) > 1.0:
        rgb = [v / 255.0 for v in rgb]
    return tuple(min(1.0, max(0.0, v)) for v in rgb)


def _parse_alpha(value):
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return 1.0


def _clean_texture(value):
    """VTF path under materials/, with stray materials/ prefix, doubled slashes and .vtf removed."""
    parts = [p for p in value.strip().lower().replace("\\", "/").split("/") if p and p != "."]
    if parts and parts[0] == "materials":
        parts = parts[1:]
    if parts and parts[-1].endswith(".vtf"):
        parts[-1] = parts[-1][:-4]
    return "/".join(parts)


def _vmt_path(value):
    """A VMT path for GameFS.read, accepting includes with or without materials/ and .vmt."""
    parts = [p for p in value.strip().replace("\\", "/").split("/") if p and p != "."]
    if not parts:
        return ""
    if parts[0].lower() != "materials":
        parts.insert(0, "materials")
    if not parts[-1].lower().endswith(".vmt"):
        parts[-1] += ".vmt"
    return "/".join(parts)


def _asked(requester):
    return f" (asked by {requester})" if requester else ""


class MaterialLoader:
    def __init__(self, fs, report=None, log=print):
        self.fs = fs
        self.report = report if report is not None else TextureReport()
        self.texture_cache = TextureCache()
        self._cache = {}
        self._log = log

    def _emit(self, kind, name, requester, message):
        issue = self.report.add(kind, name, requester, message)
        if issue is not None and self._log is not None:
            self._log(f"  warning: {message}")
        return issue

    def _report_material_error(self, name, requester, error):
        if error.startswith("missing"):
            message = f"missing material 'materials/{name}.vmt'{_asked(requester)}"
        else:
            message = f"bad material 'materials/{name}.vmt': {error}{_asked(requester)}"
        return self._emit("material", name, requester, message)

    def _load_vmt(self, path, depth=0):
        if depth > 4:
            return None, None, "patch include chain is too deep"
        data = self.fs.read(path)
        if data is None:
            return None, None, "missing"
        try:
            vmt = read_vmt(data, path)
        except (SourceFormatError, UnicodeError, ValueError) as exc:
            return None, None, str(exc)
        shader, params = vmt.shader, vmt.params
        if shader == "patch":
            inc = params.get("include")
            if not isinstance(inc, str) or not inc.strip():
                return None, None, f"{path}: patch has no include"
            inc_path = _vmt_path(inc)
            base_shader, base, err = self._load_vmt(inc_path, depth + 1)
            if base is None:
                if err == "missing":
                    return None, None, f"{path}: patch include {inc_path} is missing"
                return None, None, f"{path}: patch include failed: {err}"
            merged = dict(base)
            insert = params.get("insert")
            if isinstance(insert, dict):
                for key, value in insert.items():
                    merged.setdefault(key, value)
            replace = params.get("replace")
            if isinstance(replace, dict):
                merged.update(replace)
            return base_shader, merged, None
        return shader, params, None

    @staticmethod
    def _apply_params(mat, shader, params):
        flat = dict(params)
        for value in params.values():
            if isinstance(value, dict):
                for key, inner in value.items():
                    flat.setdefault(key, inner)
        mat.shader = (shader or "").lower()
        mat.params = flat
        bt = flat.get("$basetexture")
        if isinstance(bt, str) and bt.strip():
            mat.base_texture = _clean_texture(bt) or None
        mat.alphatest = _truthy(flat.get("$alphatest"))
        mat.translucent = _truthy(flat.get("$translucent"))
        mat.nocull = _truthy(flat.get("$nocull"))
        mat.water = mat.shader == "water"
        mat.tint = _parse_color(flat.get("$color2", flat.get("$color")))
        if "$alpha" in flat:
            mat.alpha = _parse_alpha(flat.get("$alpha"))

    def get(self, name, requester=""):
        key = name.lower().replace("\\", "/")
        cached = self._cache.get(key)
        if cached is not None:
            if cached.error:
                self._report_material_error(key, requester, cached.error)
            return cached
        if key.startswith("hue") and ":" in key:
            deg, _, rest = key[3:].partition(":")
            src = self.get(rest, requester)
            m = Material(key)
            for attr, value in vars(src).items():
                setattr(m, attr, value)
            m.name = key
            try:
                m.hue = float(deg)
            except ValueError:
                m.hue = 0.0
            self._cache[key] = m
            return m
        if key.startswith("eye:"):
            # An eyeball with projected UVs: white with the iris in the centre half.
            src = self.get(key[4:], requester)
            m = Material(key)
            m.shader = src.shader
            m.params = src.params
            iris = src.params.get("$iris") if src.shader == "eyes" else None
            m.base_texture = _clean_texture(iris or src.base_texture or "") or None
            m.eye = True
            m.tint, m.alpha = src.tint, src.alpha
            m.error = src.error
            self._cache[key] = m
            return m
        m = Material(key)
        shader, params, error = self._load_vmt(f"materials/{key}.vmt")
        if params is None:
            m.error = error or "missing"
            self._report_material_error(key, requester, m.error)
        else:
            self._apply_params(m, shader, params)
        self._cache[key] = m
        return m

    def _eye_image(self, data, path, max_dim):
        iris = self.texture_cache.decode(data, path, max(1, int(max_dim) // 2)).convert("RGBA")
        size = max(iris.size) * 2
        iris = iris.resize((size // 2, size // 2))
        out = Image.new("RGBA", (size, size), (225, 220, 212, 255))
        out.alpha_composite(iris, (size // 4, size // 4))
        return out

    def load_texture(self, mat, max_dim, requester=""):
        """RGBA PIL image of the material's base texture at a mip no bigger than max_dim, or None."""
        if mat.error:
            self._report_material_error(mat.name, requester, mat.error)
            return None
        failure = getattr(mat, "_texture_failure", None)
        if failure is not None:
            kind, name, text = failure
            self._emit(kind, name, requester, f"{text}{_asked(requester)}")
            return None
        if not mat.base_texture:
            text = f"material '{mat.name}' has no base texture"
            mat._texture_failure = ("texture", mat.name, text)
            self._emit("texture", mat.name, requester, f"{text}{_asked(requester)}")
            return None
        name = mat.base_texture
        path = f"materials/{name}.vtf"
        data = self.fs.read(path)
        if data is None:
            text = f"missing texture '{path}' for material '{mat.name}'"
            mat._texture_failure = ("texture", name, text)
            self._emit("texture", name, requester, f"{text}{_asked(requester)}")
            return None
        try:
            if getattr(mat, "eye", False):
                return self._eye_image(data, path, max_dim)
            img = self.texture_cache.decode(data, path, max_dim).convert("RGBA")
            if getattr(mat, "hue", 0.0):
                img = self._turn_hue(img, mat.hue)
            if getattr(mat, "tint", None):
                img = self._tint(img, mat.tint)
            alpha = getattr(mat, "alpha", 1.0)
            if alpha < 0.999:
                img = self._scale_alpha(img, alpha)
            return img
        except (SourceFormatError, ValueError, OSError, MemoryError) as exc:
            text = f"bad texture '{path}' for material '{mat.name}': {exc}"
            mat._texture_failure = ("decode", name, text)
            self._emit("decode", name, requester, f"{text}{_asked(requester)}")
            return None

    def check_material(self, mat, requester=""):
        """Records a cached material's known failure for another asset that asks for it."""
        if mat.error:
            self._report_material_error(mat.name, requester, mat.error)
            return
        failure = getattr(mat, "_texture_failure", None)
        if failure is not None:
            kind, name, text = failure
            self._emit(kind, name, requester, f"{text}{_asked(requester)}")

    @staticmethod
    def _tint(img, tint):
        img = img.convert("RGBA")
        bands = img.split()
        rgb = [band.point(lambda x, m=m: min(255, int(x * m + 0.5))) for band, m in zip(bands[:3], tint)]
        return Image.merge("RGBA", (*rgb, bands[3]))

    @staticmethod
    def _scale_alpha(img, strength):
        img = img.convert("RGBA")
        a = img.getchannel("A").point(lambda x: min(255, int(x * strength + 0.5)))
        img.putalpha(a)
        return img

    @staticmethod
    def _turn_hue(img, degrees):
        img = img.convert("RGBA")
        alpha = img.getchannel("A")
        h, s, v = img.convert("RGB").convert("HSV").split()
        shift = int(round(degrees / 360.0 * 256)) % 256
        h = h.point(lambda x: (x + shift) % 256)
        out = Image.merge("HSV", (h, s, v)).convert("RGBA")
        out.putalpha(alpha)
        return out
