"""Canonical mesh pipeline for the asset converter rewrite (phase 2-3)."""

from .adapt import from_studio_model, to_studio_model
from .budget import split_budget
from .load import load_canonical, load_canonical_lods, load_model, load_model_lods
from .mesh import (CanonicalMesh, Corner, MeshValidationError, dominant_bone, normalize_weights,
                   validate_mesh, validate_model_meshes)
from .simplify import PartReport, SimplifyReport, simplify_model
from .topology import HalfEdgeTopology, edge_direction, edge_key

__all__ = [
    "CanonicalMesh", "Corner", "HalfEdgeTopology", "MeshValidationError", "PartReport",
    "SimplifyReport", "dominant_bone", "edge_direction", "edge_key", "from_studio_model",
    "load_canonical", "load_canonical_lods", "load_model", "load_model_lods", "normalize_weights",
    "simplify_model", "split_budget", "to_studio_model", "validate_mesh", "validate_model_meshes",
]
