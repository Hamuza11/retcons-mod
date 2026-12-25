"""Strict reader for Valve VPK archives (versions 1 and 2).

The directory tree, every preload block and every inline data range are bounds
checked before an entry is accepted. Bad input raises `VpkError`.
"""

import os
import struct

from .errors import SourceFormatError

VPK_SIGNATURE = 0x55AA1234
DIR_ARCHIVE = 0x7FFF


class VpkError(SourceFormatError):
    """A VPK header, directory entry or archive file is truncated or invalid."""


class VpkEntry:
    __slots__ = ("crc", "preload", "archive", "offset", "length")

    def __init__(self, crc, preload, archive, offset, length):
        self.crc = crc
        self.preload = preload
        self.archive = archive
        self.offset = offset
        self.length = length


def _norm(path):
    return str(path).replace("\\", "/").lower().lstrip("/")


def _need(data, ofs, size, path, what):
    if size < 0 or ofs < 0 or ofs + size > len(data):
        raise VpkError(f"{path}: {what} is truncated (offset {ofs}, size {size}, file {len(data)} bytes)")


class Vpk:
    """Read-only view of one `<name>_dir.vpk` and its numbered `<name>_NNN.vpk` data files."""

    def __init__(self, dir_path):
        self.dir_path = dir_path
        self.prefix = dir_path[: -len("_dir.vpk")] if dir_path.endswith("_dir.vpk") else None
        self.entries = {}
        self.data_start = 0
        self.version = 0
        self.file_data_size = 0
        self._parse()

    def _parse(self):
        with open(self.dir_path, "rb") as f:
            self.raw = f.read()
        data = self.raw
        path = self.dir_path
        _need(data, 0, 12, path, "VPK header")
        sig, version, tree_size = struct.unpack_from("<III", data, 0)
        if sig != VPK_SIGNATURE:
            raise VpkError(f"{path}: not a VPK file (signature 0x{sig:08x})")
        if version not in (1, 2):
            raise VpkError(f"{path}: unsupported VPK version {version}")
        header_size = 12 if version == 1 else 28
        _need(data, 0, header_size, path, "VPK header")
        file_data_size = 0
        extra_sections = 0
        if version == 2:
            file_data_size, archive_md5_size, other_md5_size, sig_size = struct.unpack_from("<IIII", data, 12)
            extra_sections = archive_md5_size + other_md5_size + sig_size
        tree_end = header_size + tree_size
        if tree_end > len(data):
            raise VpkError(f"{path}: VPK directory tree is truncated ({tree_end} bytes > {len(data)})")
        total_end = tree_end + file_data_size + extra_sections
        if version == 2 and total_end > len(data):
            raise VpkError(f"{path}: VPK v2 sections are truncated "
                           f"({total_end} bytes > {len(data)})")
        self.version = version
        self.file_data_size = file_data_size
        self.data_start = tree_end
        self.tree_end = tree_end

        pos = header_size

        def read_str(what):
            nonlocal pos
            if pos >= tree_end:
                raise VpkError(f"{path}: {what} string is truncated")
            end = data.find(b"\0", pos, tree_end)
            if end < 0:
                raise VpkError(f"{path}: {what} string is not terminated")
            value = data[pos:end].decode("latin-1")
            pos = end + 1
            return value

        while True:
            ext = read_str("extension")
            if not ext:
                break
            while True:
                folder = read_str("folder")
                if not folder:
                    break
                while True:
                    name = read_str("file name")
                    if not name:
                        break
                    _need(data, pos, 18, path, f"directory entry for {name}")
                    crc, preload_len, archive, offset, length, term = struct.unpack_from("<IHHIIH", data, pos)
                    pos += 18
                    if term != 0xFFFF:
                        raise VpkError(f"{path}: corrupt directory entry for {name} (terminator 0x{term:04x})")
                    _need(data, pos, preload_len, path, f"preload data for {name}")
                    preload = bytes(data[pos : pos + preload_len])
                    pos += preload_len
                    full = f"{name}.{ext}" if folder.strip() == "" else f"{folder}/{name}.{ext}"
                    if archive == DIR_ARCHIVE and length:
                        start = self.data_start + offset
                        if start < self.data_start or start + length > len(data):
                            raise VpkError(f"{path}: entry {full} data range is outside the VPK directory file")
                    self.entries[_norm(full)] = VpkEntry(crc, preload, archive, offset, length)
        if pos > tree_end:
            raise VpkError(f"{path}: VPK directory tree passes its declared size")

    def __contains__(self, path):
        return _norm(path) in self.entries

    def read(self, path):
        e = self.entries.get(_norm(path))
        if e is None:
            return None
        if e.length == 0:
            return e.preload
        if e.archive == DIR_ARCHIVE:
            archive_path, offset, limit = self.dir_path, self.data_start + e.offset, len(self.raw)
            if offset + e.length > limit:
                raise VpkError(f"{self.dir_path}: entry data is outside the VPK file")
            return e.preload + self.raw[offset : offset + e.length]
        if self.prefix is None:
            raise VpkError(f"{self.dir_path}: entry uses archive {e.archive} but there is no _dir.vpk name")
        archive_path = f"{self.prefix}_{e.archive:03d}.vpk"
        offset = e.offset
        try:
            size = os.path.getsize(archive_path)
        except OSError as exc:
            raise VpkError(f"{self.dir_path}: archive {archive_path} is missing: {exc}") from exc
        if offset < 0 or offset + e.length > size:
            raise VpkError(f"{self.dir_path}: entry range is outside archive {archive_path} ({size} bytes)")
        with open(archive_path, "rb") as f:
            f.seek(offset)
            blob = f.read(e.length)
        if len(blob) != e.length:
            raise VpkError(f"{self.dir_path}: short read from archive {archive_path}")
        return e.preload + blob


def read_vpk(dir_path):
    """Opens and strictly validates a VPK directory file."""
    return Vpk(dir_path)


__all__ = ["DIR_ARCHIVE", "VPK_SIGNATURE", "Vpk", "VpkEntry", "VpkError", "read_vpk"]
