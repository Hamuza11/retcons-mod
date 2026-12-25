"""Content-hash texture cache and missing-texture report.

The cache stores parsed VTF files and decoded RGBA images by the SHA-256 of the
VTF bytes, so the same texture content is decoded once even when several paths
or materials ask for it.
"""

import hashlib
from dataclasses import dataclass

from ..source.vtf import VtfFile


@dataclass(frozen=True)
class TextureIssue:
    kind: str          # "material", "texture" or "decode"
    name: str
    requester: str
    message: str


class TextureReport:
    """Collects missing or bad materials and textures with the asset that asked."""

    def __init__(self):
        self.issues = []
        self._seen = set()

    def add(self, kind, name, requester, message):
        key = (kind, str(name).lower().replace("\\", "/"), requester)
        if key in self._seen:
            return None
        self._seen.add(key)
        issue = TextureIssue(kind, str(name), requester, message)
        self.issues.append(issue)
        return issue

    @property
    def missing_materials(self):
        return [issue for issue in self.issues if issue.kind == "material"]

    @property
    def missing_textures(self):
        return [issue for issue in self.issues if issue.kind == "texture"]

    @property
    def decode_errors(self):
        return [issue for issue in self.issues if issue.kind == "decode"]

    def for_requester(self, requester):
        return [issue for issue in self.issues if issue.requester == requester]

    def __len__(self):
        return len(self.issues)

    def __bool__(self):
        return bool(self.issues)


class TextureCache:
    """Decoded texture cache keyed by VTF content hash and mip level."""

    def __init__(self):
        self._vtfs = {}
        self._images = {}
        self.vtf_loads = 0
        self.vtf_hits = 0
        self.decode_misses = 0
        self.decode_hits = 0

    def load_vtf(self, data, path="<vtf>"):
        digest = hashlib.sha256(bytes(data)).hexdigest()
        vtf = self._vtfs.get(digest)
        if vtf is None:
            vtf = VtfFile(data, path)
            self._vtfs[digest] = vtf
            self.vtf_loads += 1
        else:
            self.vtf_hits += 1
        return digest, vtf

    def decode(self, data, path="<vtf>", max_dim=256):
        digest, vtf = self.load_vtf(data, path)
        level = vtf.pick_level(max(1, int(max_dim)))
        key = (digest, level)
        image = self._images.get(key)
        if image is None:
            image = vtf.decode(level)
            self._images[key] = image
            self.decode_misses += 1
        else:
            self.decode_hits += 1
        return image

    @property
    def image_count(self):
        return len(self._images)

    @property
    def vtf_count(self):
        return len(self._vtfs)

    def stats(self):
        return {
            "vtf_loads": self.vtf_loads,
            "vtf_hits": self.vtf_hits,
            "decode_misses": self.decode_misses,
            "decode_hits": self.decode_hits,
            "vtf_entries": len(self._vtfs),
            "image_entries": len(self._images),
        }

    def clear(self):
        self._vtfs.clear()
        self._images.clear()
        self.vtf_loads = self.vtf_hits = self.decode_misses = self.decode_hits = 0
