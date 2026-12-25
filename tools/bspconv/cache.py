"""Content-hash build cache for incremental conversions.

The cache is a small JSON file in the output folder. Each entry stores the
fingerprint of all inputs (source hashes, preset, converter version and any
build options) and the hashes of the outputs it produced. A build is skipped
only when the fingerprint matches and every recorded output still exists with
the same content hash. A failed build never records an entry.
"""

import json
import os

from .config import CONVERTER_VERSION
from .report import atomic_write_text, sha256_file

CACHE_VERSION = 1
MODEL_SUFFIXES = (".mdl", ".vvd", ".dx90.vtx", ".vtx")


def _fs_bytes(fs, path):
    try:
        data = fs.read(path)
    except Exception:
        return None
    return bytes(data) if data is not None else None


def model_source_info(fs, mdl_path, read_textures=False):
    """(hash, total bytes) of a model's own files in a GameFS (mdl, vvd, vtx)."""
    h = None
    total = 0
    stem = mdl_path[:-4] if mdl_path.lower().endswith(".mdl") else mdl_path
    for suffix in MODEL_SUFFIXES:
        data = _fs_bytes(fs, stem + suffix)
        if data is None:
            continue
        if h is None:
            import hashlib
            h = hashlib.sha256()
        h.update(suffix.encode("ascii") + b"\0")
        h.update(len(data).to_bytes(8, "little"))
        h.update(data)
        total += len(data)
    return (h.hexdigest() if h is not None else None), total


class BuildCache:
    """Loads, updates and atomically saves the output folder's cache file."""

    def __init__(self, path):
        self.path = path
        self.entries = {}
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict) and data.get("version") == CACHE_VERSION and isinstance(data.get("entries"), dict):
            self.entries = data["entries"]
        else:
            self.entries = {}
        return self.entries

    def save(self):
        data = {"version": CACHE_VERSION, "converter_version": CONVERTER_VERSION, "entries": self.entries}
        atomic_write_text(self.path, json.dumps(data, indent=2, sort_keys=True) + "\n")

    @staticmethod
    def fingerprint(parts):
        """SHA-256 over ordered JSON-safe parts (strings, numbers, bytes)."""
        import hashlib
        h = hashlib.sha256()
        h.update(CONVERTER_VERSION.encode("ascii") + b"\0")
        for part in parts:
            if isinstance(part, (bytes, bytearray)):
                kind, value = b"b", bytes(part)
            else:
                kind, value = b"s", str(part).encode("utf-8")
            h.update(kind + len(value).to_bytes(8, "little") + value)
        return h.hexdigest()

    @staticmethod
    def file_fingerprint(paths):
        h = []
        for path in paths:
            try:
                h.append((path, sha256_file(path), os.path.getsize(path)))
            except OSError:
                h.append((path, None, 0))
        return BuildCache.fingerprint([repr(h)])

    @staticmethod
    def model_fingerprint(fs, mdl_paths, extra=()):
        parts = []
        for path in mdl_paths:
            digest, size = model_source_info(fs, path)
            parts.append((path.lower(), digest, size))
        return BuildCache.fingerprint([repr(parts), repr(tuple(extra))])

    def lookup(self, key, fingerprint):
        """The cache entry when its fingerprint matches, else None."""
        entry = self.entries.get(key)
        if not isinstance(entry, dict):
            return None
        if entry.get("fingerprint") != fingerprint:
            return None
        return entry

    def should_skip(self, key, fingerprint, outputs=()):
        """Returns the cached entry when all outputs still match, else None."""
        entry = self.lookup(key, fingerprint)
        if entry is None:
            return None
        recorded = entry.get("outputs") or {}
        if not recorded:
            return None
        for path, info in recorded.items():
            if not os.path.isfile(path):
                return None
            try:
                if os.path.getsize(path) != info.get("size"):
                    return None
                if sha256_file(path) != info.get("hash"):
                    return None
            except OSError:
                return None
        return entry

    def record(self, key, fingerprint, outputs=(), **meta):
        """Stores an entry after a successful build and saves the cache."""
        out = {}
        for path in outputs:
            if path and os.path.isfile(path):
                out[path] = {"hash": sha256_file(path), "size": os.path.getsize(path)}
        entry = {"fingerprint": fingerprint, "outputs": out}
        entry.update(meta)
        self.entries[key] = entry
        self.save()
        return entry

    def clear(self):
        self.entries = {}
        self.save()


def output_paths(*paths):
    return [p for p in paths if p]
