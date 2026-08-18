"""Local-file provider for manually supplied or licensed clips."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Sequence

from ..models import ClipSource
from .base import ProviderIssue


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


class LocalClipProvider:
    provider_name = "local"

    def __init__(
        self,
        sources: Sequence[ClipSource],
        allowed_roots: Sequence[Path] = (),
    ) -> None:
        self._sources = tuple(sources)
        self._allowed_roots = tuple(Path(root).expanduser().resolve() for root in allowed_roots)
        self._issues: list[ProviderIssue] = []

    @property
    def issues(self) -> tuple[ProviderIssue, ...]:
        return tuple(self._issues)

    def iter_sources(self) -> Iterable[ClipSource]:
        self._issues.clear()
        for source in self._sources:
            candidate = source.local_path.expanduser().resolve()
            if not candidate.exists():
                self._issues.append(ProviderIssue(source.clip_id, "file does not exist"))
                continue
            if not candidate.is_file():
                self._issues.append(ProviderIssue(source.clip_id, "path is not a regular file"))
                continue
            if self._allowed_roots and not any(
                _is_under(candidate, root) for root in self._allowed_roots
            ):
                self._issues.append(
                    ProviderIssue(source.clip_id, "file is outside allowed roots")
                )
                continue
            yield source
