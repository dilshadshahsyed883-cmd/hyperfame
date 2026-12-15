"""Optional integration with the original Scene Builder CUDA/NVENC worker."""

from .adapter import GPUCompatibilityError, build_concat_manifest
from .bundle import prepare_project_bundle, read_bundle_manifest

__all__ = [
    "GPUCompatibilityError",
    "build_concat_manifest",
    "prepare_project_bundle",
    "read_bundle_manifest",
]
