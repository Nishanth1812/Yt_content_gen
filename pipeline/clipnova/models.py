"""Small immutable data contracts shared by ClipNova ingestion providers."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class ClipRights:
    """Evidence that a supplied clip may be processed and published."""

    status: str
    license_name: str
    proof_reference: str
    attribution: str
    expires_at: date | None = None


@dataclass(frozen=True)
class ClipSource:
    """A validated clip source plus the metadata needed downstream.

    A clip is either a local file (``local_path``) or a remote URL
    (``download_url``). The rights boundary still applies to both.
    """

    clip_id: str
    local_path: Path | None
    creator: str
    source_url: str
    rights: ClipRights
    game: str
    title: str
    tags: tuple[str, ...] = ()
    download_url: str = ""

    @property
    def needs_download(self) -> bool:
        return bool(self.download_url)