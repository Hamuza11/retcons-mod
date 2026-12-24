"""Resolves map material names to base textures and render flags, by reading VMT files."""

import re

from .vtf import Vtf


def parse_keyvalues(text):
    """Minimal KeyValues parser. Returns nested dicts with lower-cased keys; first value wins."""
    tokens = _tokenize(text)
    pos = 0

    def parse_block():
        nonlocal pos
        out = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok == "}":
                pos += 1
                return out
            key = tok.lower()
            pos += 1
            if pos >= len(tokens):
                break
            if tokens[pos] == "{":
                pos += 1
                val = parse_block()
            else:
                val = tokens[pos]
                pos += 1
                # Platform conditionals such as [$X360] trail the value. Skip them.
                if pos < len(tokens) and tokens[pos].startswith("[") and tokens[pos].endswith("]"):
                    pos += 1
            out.setdefault(key, val)
        return out

    return parse_block()


def _tokenize(text):
    toks = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif c in "{}":
            toks.append(c)
            i += 1
        elif c == '"':
            j = text.find('"', i + 1)
            if j < 0:
                j = n
            toks.append(text[i + 1 : j])
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in " \t\r\n{}\"":
                j += 1
            toks.append(text[i:j])
            i = j
    return toks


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


class MaterialLoader:
    def __init__(self, fs):
        self.fs = fs
        self._cache = {}

    def _load_vmt(self, path, depth=0):
        data = self.fs.read(path)
        if data is None or depth > 4:
            return None, None
        kv = parse_keyvalues(data.decode("latin-1"))
        if not kv:
            return None, None
        shader, params = next(iter(kv.items()))
        if not isinstance(params, dict):
            return shader, {}
        if shader == "patch":
            inc = _vmt_path(params.get("include", "")) if isinstance(params.get("include"), str) else ""
            base_shader, base = self._load_vmt(inc, depth + 1) if inc else (None, None)
            if base is None:
                return None, None
            merged = dict(base)
            extra = params.get("insert")
            if isinstance(extra, dict):
                for k, v in extra.items():
                    merged.setdefault(k, v)
            extra = params.get("replace")
            if isinstance(extra, dict):
                merged.update(extra)
            return base_shader, merged
        return shader, params

    def get(self, name):
        key = name.lower().replace("\\", "/")
        if key in self._cache:
            return self._cache[key]
        if key.startswith("hue") and ":" in key:
            # Same material with its colours turned round the colour wheel (props.txt hue=N)
            deg, _, rest = key[3:].partition(":")
            src = self.get(rest)
            m = Material(key)
            for k, v in vars(src).items():
                setattr(m, k, v)
            m.name = key
            m.hue = float(deg)
            self._cache[key] = m
            return m
        if key.startswith("eye:"):
            # An eyeball with projected UVs (models.py): white with the iris in the centre half
            src = self.get(key[4:])
            m = Material(key)
            m.shader = src.shader
            m.params = src.params
            iris = src.params.get("$iris") if src.shader == "eyes" else None
            m.base_texture = (iris or src.base_texture or "").lower().replace("\\", "/") or None
            m.eye = True
            m.tint, m.alpha = getattr(src, "tint", None), getattr(src, "alpha", 1.0)
            self._cache[key] = m
            return m
        m = Material(key)
        shader, params = self._load_vmt(f"materials/{key}.vmt")
        if params is not None:
            # Some shaders keep their real params in a fallback block such as "lightmappedgeneric_dx9".
            flat = dict(params)
            for v in params.values():
                if isinstance(v, dict):
                    for k2, v2 in v.items():
                        flat.setdefault(k2, v2)
            m.shader = (shader or "").lower()
            m.params = flat
            bt = flat.get("$basetexture")
            if isinstance(bt, str) and bt.strip():
                m.base_texture = _clean_texture(bt) or None
            m.alphatest = _truthy(flat.get("$alphatest"))
            m.translucent = _truthy(flat.get("$translucent"))
            m.nocull = _truthy(flat.get("$nocull"))
            m.water = m.shader == "water"
            m.tint = _parse_color(flat.get("$color2", flat.get("$color")))
            if "$alpha" in flat:
                m.alpha = _parse_alpha(flat.get("$alpha"))
        self._cache[key] = m
        return m

    def load_texture(self, mat, max_dim):
        """PIL RGBA image of the material's base texture at a mip no bigger than max_dim, or None."""
        if not mat.base_texture:
            return None
        data = self.fs.read(f"materials/{mat.base_texture}.vtf")
        if data is None:
            return None
        try:
            vtf = Vtf(data)
            if getattr(mat, "eye", False):
                return self._eye_image(vtf, max_dim)
            img = vtf.decode(vtf.pick_level(max_dim))
            if getattr(mat, "hue", 0.0):
                img = self._turn_hue(img, mat.hue)
            if getattr(mat, "tint", None):
                img = self._tint(img, mat.tint)
            alpha = getattr(mat, "alpha", 1.0)
            if alpha < 0.999:
                img = self._scale_alpha(img, alpha)
            return img
        except (ValueError, OSError) as e:
            print(f"  warning: {mat.base_texture}.vtf: {e}")
            return None

    @staticmethod
    def _tint(img, tint):
        from PIL import Image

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
        from PIL import Image

        img = img.convert("RGBA")
        alpha = img.getchannel("A")
        h, s, v = img.convert("RGB").convert("HSV").split()
        shift = int(round(degrees / 360.0 * 256)) % 256
        h = h.point(lambda x: (x + shift) % 256)
        out = Image.merge("HSV", (h, s, v)).convert("RGBA")
        out.putalpha(alpha)
        return out

    @staticmethod
    def _eye_image(vtf, max_dim):
        from PIL import Image

        iris = vtf.decode(vtf.pick_level(max_dim // 2)).convert("RGBA")
        size = max(iris.size) * 2
        iris = iris.resize((size // 2, size // 2))
        out = Image.new("RGBA", (size, size), (225, 220, 212, 255))
        out.alpha_composite(iris, (size // 4, size // 4))
        return out
