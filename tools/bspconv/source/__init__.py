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
