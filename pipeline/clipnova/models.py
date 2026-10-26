"""Small immutable data contracts shared by ClipNova processing."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ClipSource:
    """A clip to process: either a local file or a URL to download."""

    clip_id: str
    local_path: Path | None = None
    download_url: str = ""
    title: str = ""
    game: str = ""
    tags: tuple[str, ...] = ()

    @property
    def needs_download(self) -> bool:
        return bool(self.download_url)
