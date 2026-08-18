"""ClipNova pipeline primitives for viral gaming clip generation."""

from .manifest import ManifestError, ManifestLoadResult, load_manifest
from .models import ClipRights, ClipSource

__all__ = [
    "ClipRights",
    "ClipSource",
    "ManifestError",
    "ManifestLoadResult",
    "load_manifest",
]