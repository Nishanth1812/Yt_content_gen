"""Stable provider contract for current and future authorized sources."""

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Protocol

from ..models import ClipSource


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class ProviderIssue:
    clip_id: str
    message: str


class ClipProvider(Protocol):
    provider_name: str
    issues: tuple[ProviderIssue, ...]

    def iter_sources(self) -> Iterable[ClipSource]:
        """Yield only source records that are ready for safe staging."""

