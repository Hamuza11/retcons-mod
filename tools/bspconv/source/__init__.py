"""Strict source readers for the asset converter rewrite."""

from .studio import (
    MdlBodyPart,
    MdlBone,
    MdlEye,
    MdlFile,
    MdlMesh,
    MdlModel,
    SourceFormatError,
    VvdFile,
    VvdFixup,
    VvdLodLayout,
    VvdVertex,
    VtxFile,
    read_mdl,
    read_vvd,
    read_vtx,
)
from .audio import AudioFormatError, decode_msadpcm, read_wav
from .bsp import BspHeader, BspHeaderError, GoldsrcHeader, read_goldsrc_header, read_source_header
from .vmt import VmtFile, parse_keyvalues, read_vmt
from .vpk import Vpk, VpkEntry, VpkError, read_vpk
from .vtf import Vtf, VtfFile

__all__ = [
    "AudioFormatError",
    "BspHeader",
    "BspHeaderError",
    "GoldsrcHeader",
    "MdlBodyPart",
    "MdlBone",
    "MdlEye",
    "MdlFile",
    "MdlMesh",
    "MdlModel",
    "SourceFormatError",
    "VmtFile",
    "Vtf",
    "Vpk",
    "VpkEntry",
    "VpkError",
    "VtfFile",
    "VvdFile",
    "VvdFixup",
    "VvdLodLayout",
    "VvdVertex",
    "VtxFile",
    "decode_msadpcm",
    "parse_keyvalues",
    "read_goldsrc_header",
    "read_mdl",
    "read_source_header",
    "read_vmt",
    "read_vpk",
    "read_wav",
    "read_vvd",
    "read_vtx",
]
