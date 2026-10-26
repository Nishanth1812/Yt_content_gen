"""ClipNova ingestion provider interfaces and implementations."""

from .base import ClipProvider, ProviderIssue
from .local import LocalClipProvider

__all__ = ["ClipProvider", "LocalClipProvider", "ProviderIssue"]
