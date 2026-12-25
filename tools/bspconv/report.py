"""Build manifests, size reports and atomic output writes.

Every build writes a JSON manifest next to its output. The manifest records the
source path, content hash, converter version, preset, original and converted
sizes, LOD, triangle count, warnings and skipped assets. `BuildReport` also
prints a short summary with the total sizes, savings and skipped assets.
"""

import datetime
import hashlib
import json
import os
import tempfile

from .config import CONVERTER_VERSION

MANIFEST_VERSION = 1
MANIFEST_SUFFIX = ".manifest.json"
CACHE_FILENAME = ".bspconv-cache.json"


def sha256_bytes(data):
    return hashlib.sha256(bytes(data)).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def format_bytes(n):
    n = float(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024.0 or unit == "GB":
            if unit == "B":
                return f"{sign}{int(n)} B"
            return f"{sign}{n:.1f} {unit}"
        n /= 1024.0
    return f"{sign}{n:.1f} GB"


def _atomic_tmp(path, mode):
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    return tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=directory)


def atomic_write(path, data, mode="wb"):
    """Writes `data` to a temporary file beside `path`, then replaces it atomically."""
    fd, tmp = _atomic_tmp(path, mode)
    try:
        with os.fdopen(fd, mode) as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path, text, encoding="utf-8", newline="\n"):
    fd, tmp = _atomic_tmp(path, "w")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline=newline) as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def manifest_path(output_path):
    """The manifest file written beside an output file."""
    return output_path + MANIFEST_SUFFIX


def is_build_metadata(path):
    """True for PC-side build manifests and cache files, which are not PSP game data."""
    name = os.path.basename(str(path))
    return name == CACHE_FILENAME or name.endswith(MANIFEST_SUFFIX)


def _warnings_list(warnings):
    if warnings is None:
        return []
    if isinstance(warnings, str):
        return [warnings]
    return [str(w) for w in warnings]


class BuildReport:
    """One build's manifest and size summary."""

    def __init__(self, kind, preset=None, output=None, *, command=None, version=CONVERTER_VERSION):
        self.kind = str(kind)
        self.preset = preset
        self.output = output
        self.command = command
        self.version = version
        self.assets = []

    def add(self, source, *, original_bytes=0, converted_bytes=0, hash=None, lod=None, triangles=None,
            warnings=None, output=None, **extra):
        """Records one built asset and returns its record."""
        record = {
            "source": str(source),
            "converter_version": self.version,
            "preset": self.preset,
            "hash": hash,
            "original_bytes": max(0, int(original_bytes or 0)),
            "converted_bytes": max(0, int(converted_bytes or 0)),
            "lod": lod,
            "triangles": None if triangles is None else int(triangles),
            "warnings": _warnings_list(warnings),
            "skipped": False,
            "reason": "",
        }
        if output is not None:
            record["output"] = str(output)
        for key, value in extra.items():
            if key not in record:
                record[key] = value
        self.assets.append(record)
        return record

    def skip(self, source, reason, *, original_bytes=0, hash=None, lod=None, warnings=None, **extra):
        """Records one skipped asset and returns its record."""
        record = {
            "source": str(source),
            "converter_version": self.version,
            "preset": self.preset,
            "hash": hash,
            "original_bytes": max(0, int(original_bytes or 0)),
            "converted_bytes": 0,
            "lod": lod,
            "triangles": None,
            "warnings": _warnings_list(warnings),
            "skipped": True,
            "reason": str(reason or "skipped"),
        }
        if self.output is not None:
            record["output"] = str(self.output)
        for key, value in extra.items():
            if key not in record:
                record[key] = value
        self.assets.append(record)
        return record

    # Common aliases used by callers.
    add_asset = add
    skip_asset = skip

    def summary(self):
        built = [a for a in self.assets if not a["skipped"]]
        skipped = [a for a in self.assets if a["skipped"]]
        original = sum(a["original_bytes"] for a in built)
        converted = sum(a["converted_bytes"] for a in built)
        savings = original - converted
        ratio = (float(savings) / original) if original else 0.0
        return {
            "assets": len(built),
            "skipped": len(skipped),
            "original_bytes": original,
            "converted_bytes": converted,
            "savings_bytes": savings,
            "savings_ratio": round(ratio, 6),
            "skipped_original_bytes": sum(a["original_bytes"] for a in skipped),
        }

    def to_dict(self):
        return {
            "schema": MANIFEST_VERSION,
            "converter_version": self.version,
            "kind": self.kind,
            "command": self.command,
            "preset": self.preset,
            "output": self.output,
            "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "summary": self.summary(),
            "assets": [dict(a) for a in self.assets],
            "skipped": [dict(a) for a in self.assets if a["skipped"]],
        }

    def validate(self):
        validate_manifest(self.to_dict())
        return self

    def write(self, path=None):
        """Writes the manifest atomically. Returns the manifest path."""
        if path is None:
            if not self.output:
                raise ValueError("manifest path is not set and the report has no output")
            path = manifest_path(self.output)
        data = self.to_dict()
        validate_manifest(data)
        atomic_write_text(path, json.dumps(data, indent=2, sort_keys=False) + "\n")
        return path

    def summary_line(self):
        s = self.summary()
        pct = s["savings_ratio"] * 100.0
        return (f"manifest: {self.kind}"
                f"{' [' + str(self.preset) + ']' if self.preset else ''}: "
                f"{s['assets']} asset(s), {format_bytes(s['original_bytes'])} -> "
                f"{format_bytes(s['converted_bytes'])} (saved {format_bytes(s['savings_bytes'])}, "
                f"{pct:.1f}%), skipped {s['skipped']}")

    def log_summary(self, log=print):
        if log:
            log("  " + self.summary_line())
        return self.summary()


def validate_manifest(data):
    """Checks a manifest dictionary. Raises ValueError when a required field is wrong."""
    if not isinstance(data, dict):
        raise ValueError("manifest must be a JSON object")
    if data.get("schema") != MANIFEST_VERSION:
        raise ValueError(f"manifest schema {data.get('schema')!r} is not {MANIFEST_VERSION}")
    for key in ("converter_version", "kind", "summary"):
        if key not in data:
            raise ValueError(f"manifest is missing {key!r}")
    summary = data["summary"]
    if not isinstance(summary, dict):
        raise ValueError("manifest summary must be an object")
    for key in ("assets", "skipped", "original_bytes", "converted_bytes", "savings_bytes", "savings_ratio"):
        if key not in summary:
            raise ValueError(f"manifest summary is missing {key!r}")
    for key in ("assets", "skipped"):
        if isinstance(summary[key], bool) or not isinstance(summary[key], int) or summary[key] < 0:
            raise ValueError(f"manifest summary {key!r} must be a non-negative integer")
    for key in ("original_bytes", "converted_bytes", "savings_bytes"):
        if isinstance(summary[key], bool) or not isinstance(summary[key], int):
            raise ValueError(f"manifest summary {key!r} must be an integer")
    if not isinstance(summary["savings_ratio"], (int, float)) or isinstance(summary["savings_ratio"], bool):
        raise ValueError("manifest summary savings_ratio must be a number")
    assets = data.get("assets")
    skipped = data.get("skipped")
    if not isinstance(assets, list) or not isinstance(skipped, list):
        raise ValueError("manifest assets and skipped must be lists")
    required = ("source", "converter_version", "preset", "hash", "original_bytes", "converted_bytes",
                "lod", "triangles", "warnings", "skipped", "reason")
    for i, asset in enumerate(assets):
        if not isinstance(asset, dict):
            raise ValueError(f"manifest asset {i} must be an object")
        for key in required:
            if key not in asset:
                raise ValueError(f"manifest asset {i} is missing {key!r}")
        if not isinstance(asset["original_bytes"], int) or asset["original_bytes"] < 0:
            raise ValueError(f"manifest asset {i} has a bad original_bytes")
        if not isinstance(asset["converted_bytes"], int) or asset["converted_bytes"] < 0:
            raise ValueError(f"manifest asset {i} has a bad converted_bytes")
        if not isinstance(asset["warnings"], list):
            raise ValueError(f"manifest asset {i} warnings must be a list")
        if not isinstance(asset["skipped"], bool):
            raise ValueError(f"manifest asset {i} skipped must be a boolean")
    if len(skipped) != sum(1 for a in assets if a.get("skipped")):
        raise ValueError("manifest skipped list does not match assets")
    for entry in skipped:
        if entry not in assets:
            raise ValueError("manifest skipped entry is not in assets")
    built = [a for a in assets if not a["skipped"]]
    if summary["assets"] != len(built) or summary["skipped"] != len(skipped):
        raise ValueError("manifest summary asset counts do not match assets")
    original = sum(a["original_bytes"] for a in built)
    converted = sum(a["converted_bytes"] for a in built)
    savings = original - converted
    if summary["original_bytes"] != original or summary["converted_bytes"] != converted:
        raise ValueError("manifest summary sizes do not match assets")
    if summary["savings_bytes"] != savings:
        raise ValueError("manifest summary savings do not match asset sizes")
    ratio = (float(savings) / original) if original else 0.0
    if abs(float(summary["savings_ratio"]) - ratio) > 1e-4:
        raise ValueError("manifest summary savings_ratio does not match asset sizes")
    return data


def read_manifest(path):
    with open(path, encoding="utf-8") as f:
        return validate_manifest(json.load(f))
