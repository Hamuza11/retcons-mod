"""Facade for the strict Source studio model readers (MDL, VVD and VTX)."""

from .errors import SourceFormatError
from .mdl import (
    MdlBodyPart,
    MdlBone,
    MdlEye,
    MdlFile,
    MdlMesh,
    MdlModel,
    read_mdl,
)
from .vvd import VvdFile, VvdFixup, VvdLodLayout, VvdVertex, read_vvd
from .vtx import VtxFile, read_vtx

__all__ = [
    "MdlBodyPart",
    "MdlBone",
    "MdlEye",
    "MdlFile",
    "MdlMesh",
    "MdlModel",
    "SourceFormatError",
    "VvdFile",
    "VvdFixup",
    "VvdLodLayout",
    "VvdVertex",
    "VtxFile",
    "read_mdl",
    "read_vvd",
    "read_vtx",
]
