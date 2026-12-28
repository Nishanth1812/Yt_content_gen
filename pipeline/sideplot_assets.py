"""Find, rank and cache visual and audio material for a Sideplot plan.

Real, contextually accurate material comes first: archival and public-domain
sources outrank licensed stock, and stock outranks a generated card. Every
candidate is scored before it is chosen, every download is verified and
content-addressed, and every substitution is recorded so a reviewer can see
what the video is actually made of.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
import urllib.parse
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Protocol, Sequence

from core.config import SIDELPLOT_PROFILE, SideplotProfile
from pipeline.artifacts import file_hash
from pipeline.sideplot_media import download_verified_url, manifest_url, probe_media
from pipeline.sideplot_planner import ScenePlan

_WORD = re.compile(r"[a-z0-9]+")
_TAG = re.compile(r"<[^>]+>")


def load_environment() -> None:
    """Load .env once so provider keys and paths resolve the way the CLI expects."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

# Titles that advertise the wrong kind of material for a documentary short.
_REJECTED_TITLE_TERMS = (
    "watermark", "logo template", "mockup", "3d render", "ai generated", "stock footage placeholder",
    "intro", "outro", "template", "tutorial", "how to", "advertisement", "sale",
)
_GRAPHIC_TITLE_TERMS = (
    "map", "chart", "graph", "diagram", "spectrum", "waveform", "screen", "display", "photograph",
    "document", "scan", "poster", "plaque", "sign", "portrait", "landscape", "aerial",
)
_PROVIDER_WEIGHT = {"wikimedia": 1.0, "internet_archive": 1.0, "pexels": 0.8}
# Which provider answers first for which medium. Real vertical footage comes
# from licensed stock; archival stills come from Commons. Archival video is a
# last resort because the files are enormous.
_PROVIDER_ORDER = {
    "video": ("pexels", "internet_archive", "wikimedia"),
    "image": ("wikimedia", "pexels", "internet_archive"),
    "audio": ("internet_archive",),
}
_PROVIDER_MEDIA = {
    "pexels": ("video", "image"),
    "wikimedia": ("image",),
    "internet_archive": ("video", "audio"),
}
_MAX_AUDIO_BYTES = 60 * 1024 * 1024
_MAX_VIDEO_BYTES = 250 * 1024 * 1024
# Provider calls allowed per scene. Enough to compare sources and queries,
# small enough that a build cannot spend minutes widening a search.
_SEARCH_BUDGET = 8
# A candidate that shares nothing with a specific query is not a fallback,
# it is filler. This score removes it from consideration entirely.
_IRRELEVANT_SCORE = -1000.0
_MIN_QUERY_OVERLAP = 0.25
_BONUS_QUERY_OVERLAP = 0.34
# Rights gate, applied before a candidate can be ranked or downloaded.
# Internet Archive hosts many YouTube re-uploads; those carry third-party
# rights, so only identifiers on this allowlist (SIDEPLOT_IA_ALLOWLIST, comma
# separated) may use a mirror-looking name.
_IA_MIRROR = re.compile(r"(^|[-_])(youtube|yt|ytdl|youtubedl)([-_]|$)|\[[A-Za-z0-9_-]{11}\]", re.I)
# Stock agencies whose previews and downloads carry burned-in watermarks.
_WATERMARKED_SOURCES = (
    "shutterstock", "gettyimages", "istockphoto", "alamy", "depositphotos", "adobestock",
    "dreamstime", "123rf", "videoblocks", "storyblocks", "pond5", "envato", "vecteezy",
)


def _ia_allowlist() -> set[str]:
    return {item.strip().lower() for item in os.getenv("SIDEPLOT_IA_ALLOWLIST", "").split(",") if item.strip()}


def rights_rejection(candidate: "AssetCandidate") -> str:
    """Why this candidate may never be used, or '' when its rights look publishable."""
    if str(candidate.license or "unknown").strip().lower() in {"", "unknown", "license unknown"}:
        return "license unknown"
    haystack = f"{candidate.url} {candidate.page_url} {candidate.title}".lower()
    if any(name in haystack for name in _WATERMARKED_SOURCES) or "watermark" in haystack:
        return "known watermarked source"
    if candidate.provider == "internet_archive":
        identifier = urllib.parse.unquote(candidate.page_url.rstrip("/").rsplit("/", 1)[-1]).lower()
        if identifier not in _ia_allowlist() and (_IA_MIRROR.search(identifier) or _IA_MIRROR.search(candidate.title)):
            return "non-allowlisted Internet Archive YouTube mirror"
    return ""


# Wikimedia and Internet Archive both reject or throttle clients without one.
USER_AGENT = "SideplotShorts/1.0 (vertical documentary research pipeline)"


def _http_headers() -> dict[str, str]:
    return {"User-Agent": USER_AGENT, "Accept": "application/json"}


@dataclass(frozen=True)
class AssetCandidate:
    """One search result, before it has been judged or downloaded."""

    provider: str
    media_type: str
    url: str
    title: str
    page_url: str = ""
    license: str = "unknown"
    author: str = ""
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    size_bytes: int | None = None
    query: str = ""
    provenance: str = ""
    score: float = 0.0
    reasons: tuple[str, ...] = ()

    @property
    def identity(self) -> str:
        return hashlib.sha256(f"{self.provider}|{self.url}".encode("utf-8")).hexdigest()[:16]


@dataclass
class ResolvedAsset:
    """A chosen, downloaded and probed asset with its full provenance."""

    asset_id: str
    scene_id: str
    path: Path
    media_type: str
    role: str
    provider: str
    title: str
    license: str
    author: str
    source_url: str
    page_url: str = ""
    provenance_note: str = ""
    query: str = ""
    score: float = 0.0
    reasons: tuple[str, ...] = ()
    generated: bool = False
    media: dict[str, Any] = field(default_factory=dict)

    def to_manifest(self) -> dict[str, Any]:
        return {
            "id": self.asset_id,
            "scene_id": self.scene_id,
            "type": self.media_type,
            "role": self.role,
            "provider": self.provider,
            "title": self.title,
            "license": self.license,
            "author": self.author,
            "source_url": manifest_url(self.source_url) if self.source_url else "",
            "page_url": self.page_url,
            "provenance_note": self.provenance_note,
            "query": self.query,
            "score": round(self.score, 2),
            "reasons": list(self.reasons),
            "generated": self.generated,
            "path": str(self.path),
            "sha256": file_hash(self.path),
            **self.media,
        }


class AssetProvider(Protocol):
    """A searchable source of licensed or public-domain media."""

    name: str

    def search(self, query: str, *, media_type: str, limit: int) -> list[AssetCandidate]:
        ...


def _clean_html(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", str(value or "")))).strip()


def _page_title(url: str) -> str:
    """Recover a readable title from a stock page slug such as ``radio-dial-123``."""
    segments = [part for part in str(url or "").split("?")[0].split("/") if part]
    if not segments:
        return ""
    slug = re.sub(r"-\d+$", "", segments[-1])
    slug = re.sub(r"[-_]+", " ", slug).strip()
    return slug if len(slug) > 2 else ""


def _tokens(text: str) -> set[str]:
    return {token for token in _WORD.findall(str(text or "").lower()) if len(token) > 2}


# Words that match almost anything: a title containing them is not evidence of
# relevance, and they let unrelated clips borrow a query's meaning.
_NOISE_TOKENS = frozenset(
    """the and for with from this that one some any all you your they their there here what when where
    which who how why not but its it's out off over under near into onto very just more most other
    another about above after again against because been before below between both during each few
    further once only own same then too own
    key light lights screen view views close footage video shot image photo picture art design
    template logo clip clips scene background detail details colour color style""".split()
)


def _relevance_tokens(text: str) -> set[str]:
    """Tokens that can actually demonstrate a match."""
    return {token for token in _tokens(text) if token not in _NOISE_TOKENS}


def _license_from_name(name: str) -> str:
    lowered = str(name or "").lower()
    if "cc0" in lowered or "public domain" in lowered or "pd-" in lowered:
        return "public_domain"
    if "cc by-sa" in lowered:
        return "cc_by_sa"
    if "cc by" in lowered or "cc-by" in lowered:
        return "cc_by"
    if "attribution" in lowered:
        return "attribution_required"
    return "unknown"


class PexelsProvider:
    """Licensed stock video and photography through the existing Pexels key."""

    name = "pexels"

    def __init__(self, api_key: str, *, timeout: float = 20.0, session: Any | None = None):
        self.api_key = str(api_key or "").strip()
        self.timeout = timeout
        self.session = session

    @classmethod
    def from_env(cls, *, session: Any | None = None) -> "PexelsProvider | None":
        key = os.getenv("PEXELS_API_KEY", "").strip()
        return cls(key, session=session) if key else None

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        import requests

        getter = self.session.get if self.session is not None else requests.get
        response = getter(url, headers={"Authorization": self.api_key}, params=params, timeout=self.timeout)
        response.raise_for_status()
        return response.json()
    def search(self, query: str, *, media_type: str = "video", limit: int = 8) -> list[AssetCandidate]:
        if media_type == "video":
            data = self._get(
                "https://api.pexels.com/v1/videos/search",
                {"query": query, "per_page": limit, "orientation": "portrait", "size": "medium"},
            )
            return [candidate for item in data.get("videos", []) for candidate in (self._video(item, query),) if candidate]
        data = self._get(
            "https://api.pexels.com/v1/search",
            {"query": query, "per_page": limit, "orientation": "portrait"},
        )
        candidates = []
        for item in data.get("photos", []):
            source = item.get("src") or {}
            url = source.get("large2x") or source.get("large") or source.get("portrait")
            if not url:
                continue
            candidates.append(
                AssetCandidate(
                    provider=self.name,
                    media_type="image",
                    url=url,
                    title=" ".join(part for part in (_page_title(item.get("url")), _clean_html(item.get("alt"))) if part),
                    page_url=item.get("url", ""),
                    license="Pexels License",
                    author=(item.get("photographer") or ""),
                    width=item.get("width"),
                    height=item.get("height"),
                    query=query,
                    provenance="Pexels licensed stock",
                )
            )
        return candidates

    def _video(self, item: dict[str, Any], query: str) -> AssetCandidate | None:
        files = [entry for entry in item.get("video_files", []) if entry.get("link")]
        if not files:
            return None
        # 1080p is the output size, so prefer the smallest file that still
        # covers it instead of the largest available derivative.
        tall = [entry for entry in files if 1080 <= int(entry.get("height") or 0) <= 1920]
        pool = tall or [entry for entry in files if int(entry.get("height") or 0) >= 1080] or files
        chosen = min(pool, key=lambda entry: int(entry.get("height") or 0))
        user = item.get("user") or {}
        return AssetCandidate(
            provider=self.name,
            media_type="video",
            url=chosen["link"],
            title=_page_title(item.get("url")),
            page_url=item.get("url", ""),
            license="Pexels License",
            author=str(user.get("name", "")),
            width=chosen.get("width"),
            height=chosen.get("height"),
            duration_seconds=item.get("duration"),
            size_bytes=chosen.get("file_size"),
            query=query,
            provenance="Pexels licensed stock",
        )


class WikimediaProvider:
    """Public-domain and Creative Commons stills from Wikimedia Commons."""

    name = "wikimedia"
    endpoint = "https://commons.wikimedia.org/w/api.php"

    def __init__(self, *, timeout: float = 20.0, session: Any | None = None):
        self.timeout = timeout
        self.session = session

    def search(self, query: str, *, media_type: str = "image", limit: int = 8) -> list[AssetCandidate]:
        import requests

        if media_type != "image":
            return []
        params = {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": str(limit),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": "1600",
        }
        getter = self.session.get if self.session is not None else requests.get
        response = getter(self.endpoint, params=params, headers=_http_headers(), timeout=self.timeout)
        response.raise_for_status()
        payload = response.json()
        pages = (payload.get("query") or {}).get("pages") or []
        candidates: list[AssetCandidate] = []
        for page in pages:
            info = (page.get("imageinfo") or [{}])[0]
            if not info.get("thumburl") and not info.get("url"):
                continue
            if info.get("mime") not in {"image/jpeg", "image/png", "image/webp"}:
                continue
            extra = info.get("extmetadata") or {}
            license_name = _clean_html((extra.get("LicenseShortName") or {}).get("value", ""))
            candidates.append(
                AssetCandidate(
                    provider=self.name,
                    media_type="image",
                    url=info.get("thumburl") or info["url"],
                    title=_clean_html(page.get("title", "")).replace("File:", ""),
                    page_url=info.get("descriptionurl", ""),
                    license=_license_from_name(license_name) if license_name else "unknown",
                    author=_clean_html((extra.get("Artist") or {}).get("value", "")),
                    width=info.get("thumbwidth") or info.get("width"),
                    height=info.get("thumbheight") or info.get("height"),
                    query=query,
                    provenance=f"Wikimedia Commons ({license_name or 'license unstated'})",
                )
            )
        return candidates


class InternetArchiveProvider:
    """Public-domain recordings and archival footage, including real signals."""

    name = "internet_archive"
    search_endpoint = "https://archive.org/advancedsearch.php"
    metadata_endpoint = "https://archive.org/metadata"

    def __init__(self, *, timeout: float = 25.0, session: Any | None = None):
        self.timeout = timeout
        self.session = session

    def search(self, query: str, *, media_type: str = "audio", limit: int = 6) -> list[AssetCandidate]:
        import requests

        if media_type not in {"audio", "video"}:
            return []
        mediatype = "audio" if media_type == "audio" else "movies"
        params = [
            ("q", f'({query}) AND mediatype:{mediatype}'),
            ("fl[]", "identifier"),
            ("fl[]", "title"),
            ("fl[]", "licenseurl"),
            ("fl[]", "creator"),
            ("fl[]", "mediatype"),
            ("fl[]", "num_files"),
            ("rows", str(limit)),
            ("page", "1"),
            ("output", "json"),
        ]
        getter = self.session.get if self.session is not None else requests.get
        response = getter(self.search_endpoint, params=params, headers=_http_headers(), timeout=self.timeout)
        response.raise_for_status()
        documents = ((response.json() or {}).get("response") or {}).get("docs") or []
        candidates: list[AssetCandidate] = []
        for document in documents:
            if len(candidates) >= limit:
                break
            # Advanced Search may return an explicit, conflicting media type;
            # avoid a metadata request for records that cannot satisfy this query.
            if document.get("mediatype") and mediatype not in document["mediatype"]:
                continue
            if document.get("num_files") is not None and int(document["num_files"]) <= 0:
                continue
            candidate = self._candidate(document, media_type, query)
            if candidate:
                candidates.append(candidate)
        return candidates

    def _candidate(self, document: dict[str, Any], media_type: str, query: str) -> AssetCandidate | None:
        import requests

        identifier = str(document.get("identifier") or "").strip()
        if not identifier:
            return None
        getter = self.session.get if self.session is not None else requests.get
        response = getter(
            f"{self.metadata_endpoint}/{urllib.parse.quote(identifier)}", headers=_http_headers(), timeout=self.timeout
        )
        response.raise_for_status()
        payload = response.json() or {}
        metadata = payload.get("metadata") or {}
        chosen = _pick_archive_file(payload.get("files") or [], media_type)
        if not chosen:
            return None
        license_url = str(metadata.get("licenseurl") or "")
        return AssetCandidate(
            provider=self.name,
            media_type=media_type,
            url=f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(chosen['name'])}",
            title=_clean_html(metadata.get("title") or identifier),
            page_url=f"https://archive.org/details/{urllib.parse.quote(identifier)}",
            license=_license_from_name(license_url) if license_url else "unknown",
            author=_clean_html(metadata.get("creator") or ""),
            duration_seconds=_as_float(chosen.get("length")),
            size_bytes=int(_as_float(chosen.get("size")) or 0),
            query=query,
            provenance=f"Internet Archive item {identifier}",
        )


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


_REJECTED_FILE_FORMATS = (
    "thumb", "metadata", "text", "xml", "json", "archive", "image", "jpeg thumb", "png thumb",
    "gif thumb", "spectrogram", "waveform", "log", "cue", "playlist", "unknown",
)


def _pick_archive_file(files: Sequence[dict[str, Any]], media_type: str) -> dict[str, Any] | None:
    """Choose the smallest usable derivative so downloads stay bounded."""
    if media_type == "audio":
        preferred = ("VBR MP3", "128Kbps MP3", "256Kbps MP3", "MP3", "Flac", "WAV")
        limit = _MAX_AUDIO_BYTES
    else:
        preferred = ("h.264", "512Kb MPEG4", "MPEG4", "HiRes MPEG4", "Ogg Video")
        limit = _MAX_VIDEO_BYTES
    usable = []
    for entry in files:
        name = str(entry.get("name") or "")
        fmt = str(entry.get("format") or "").lower()
        if not name or name.startswith("__"):
            continue
        if any(term in fmt or term in name.lower() for term in _REJECTED_FILE_FORMATS):
            continue
        size = _as_float(entry.get("size")) or 0
        if size <= 0 or size > limit:
            continue
        rank = preferred.index(str(entry.get("format"))) if str(entry.get("format")) in preferred else len(preferred)
        usable.append((rank, size, entry))
    if not usable:
        return None
    usable.sort(key=lambda item: (item[0], item[1]))
    return usable[0][2]


def build_providers(
    profile: SideplotProfile | None = None, *, session: Any | None = None
) -> list[AssetProvider]:
    """Instantiate the configured providers, skipping any without credentials."""
    profile = profile or SIDELPLOT_PROFILE
    load_environment()
    available: dict[str, AssetProvider] = {
        "wikimedia": WikimediaProvider(session=session),
        "internet_archive": InternetArchiveProvider(session=session),
    }
    pexels = PexelsProvider.from_env(session=session)
    if pexels is not None:
        available["pexels"] = pexels
    ordered: list[AssetProvider] = []
    for name in profile.search_providers:
        provider = available.get(name)
        if provider is not None:
            ordered.append(provider)
    return ordered


def score_candidate(
    scene: ScenePlan,
    candidate: AssetCandidate,
    *,
    profile: SideplotProfile | None = None,
    seen_titles: Iterable[str] = (),
) -> AssetCandidate:
    """Weigh one result against the scene, rejecting material that cannot work."""
    profile = profile or SIDELPLOT_PROFILE
    reasons: list[str] = []
    score = _PROVIDER_WEIGHT.get(candidate.provider, 0.7)

    if candidate.media_type == "video" and not scene.allow_image and not scene.allow_graphic:
        score -= 4.0
    if candidate.media_type == "image" and not scene.allow_image and not scene.allow_graphic:
        score -= 4.0
    if candidate.media_type == scene.preferred_asset:
        # Matching the requested *medium* matters for video (motion is part of
        # the shot) far more than for stills, where every source returns them.
        score += 2.0 if candidate.media_type == "video" else 1.0
        reasons.append(f"matches preferred {scene.preferred_asset}")
    elif scene.preferred_asset == "graphic" and candidate.media_type == "image":
        score += 0.5
    elif scene.preferred_asset == "video" and candidate.media_type == "image":
        score -= 1.5
        reasons.append("still where motion carries the shot")
    elif scene.preferred_asset in {"image", "graphic"} and candidate.media_type == "video":
        score -= 0.5

    blocked = rights_rejection(candidate)
    if blocked:
        return replace(candidate, score=_IRRELEVANT_SCORE, reasons=(f"rights: {blocked}",))
    title_tokens = _relevance_tokens(candidate.title)
    query_tokens = _relevance_tokens(candidate.query)
    overlap = 0.0
    if query_tokens and not title_tokens:
        # No title/alt text to check against the query: relevance is unverifiable.
        return replace(candidate, score=_IRRELEVANT_SCORE, reasons=("no title or alt text to verify relevance",))
    if title_tokens and query_tokens:
        # When the subject is named by an identifier (a call sign, a frequency,
        # a model number) the result has to contain it. Without this, a story
        # about "The Buzzer" is satisfied by somebody's doorbell.
        distinctive = {token for token in query_tokens if any(char.isdigit() for char in token)}
        if distinctive and not (title_tokens & distinctive):
            return replace(
                candidate,
                score=_IRRELEVANT_SCORE,
                reasons=("does not mention the subject's identifier",),
            )
        overlap = len(title_tokens & query_tokens) / len(query_tokens)
        if overlap < _MIN_QUERY_OVERLAP:
            # A title with none of the query's words is not a match, however
            # good the source or the resolution is.
            return replace(
                candidate,
                score=_IRRELEVANT_SCORE,
                reasons=("shares nothing with the query",),
            )
        # A one-word query matches almost anything, so the bonus is damped by
        # query length and capped rather than allowed to dominate.
        specificity = min(1.0, len(query_tokens) / 3.0)
        if overlap >= _BONUS_QUERY_OVERLAP:
            score += min(2.0, overlap * 2.5 * specificity)
            reasons.append(f"title matches {overlap:.0%} of the query")
        if len(scene.visual_queries) > 1 and candidate.query == scene.visual_queries[-1]:
            score -= 1.2
            reasons.append("matched only the mood-level fallback query")

    if candidate.media_type == "video":
        height = candidate.height or 0
        if height and height < profile.video_min_height:
            score -= 3.0
            reasons.append("below the vertical resolution floor")
        elif height >= profile.video_preferred_height:
            score += 1.5
            reasons.append("full-height vertical source")
        else:
            score += 0.5
        if (candidate.width or 0) and (candidate.height or 0) and candidate.height >= candidate.width:
            score += 0.5
            reasons.append("already vertical")
        if scene.prefer_real_footage:
            score += 1.0
        needed = scene.estimated_duration
        if candidate.duration_seconds:
            if candidate.duration_seconds < needed * 0.8:
                score -= 1.5
                reasons.append("shorter than the shot needs")
            elif candidate.duration_seconds <= needed * 3:
                score += 1.0
            else:
                score += 0.25
    else:
        width = candidate.width or 0
        if width and width < profile.image_min_width:
            score -= 2.5
            reasons.append("image too small for a 1080-wide crop")
        elif width:
            score += 1.0
        if scene.prefer_real_footage and candidate.provider in profile.authentic_providers and overlap >= _BONUS_QUERY_OVERLAP:
            score += 1.5
            reasons.append("archival or public-domain source")

    if scene.preferred_asset == "graphic" and any(term in candidate.title.lower() for term in _GRAPHIC_TITLE_TERMS):
        score += 1.0
        reasons.append("reads as a real document or graphic")
    if scene.caveat and candidate.provider in profile.authentic_providers:
        score -= 0.5

    lowered_title = candidate.title.lower()
    if any(term in lowered_title for term in _REJECTED_TITLE_TERMS):
        score -= 5.0
        reasons.append("title advertises stock/template material")
    if candidate.size_bytes and candidate.size_bytes > profile.max_asset_bytes:
        score -= 2.5
        reasons.append("source file is larger than the download budget")

    normalized_title = " ".join(sorted(title_tokens))
    if normalized_title and normalized_title in set(seen_titles):
        score -= 4.0
        reasons.append("duplicate of an earlier shot")

    return replace(candidate, score=round(score, 3), reasons=tuple(reasons))


def rank_candidates(
    scene: ScenePlan,
    candidates: Iterable[AssetCandidate],
    *,
    profile: SideplotProfile | None = None,
    seen_titles: Iterable[str] = (),
) -> list[AssetCandidate]:
    """Score every candidate for a scene and return the best first."""
    profile = profile or SIDELPLOT_PROFILE
    ranked = [
        score_candidate(scene, candidate, profile=profile, seen_titles=seen_titles)
        for candidate in candidates
        if candidate.url.startswith("https://")
    ]
    ranked = [item for item in ranked if item.score > _IRRELEVANT_SCORE]
    ranked.sort(key=lambda candidate: candidate.score, reverse=True)
    return ranked[: profile.max_candidates_per_scene]


SEARCH_CACHE_SECONDS = 24 * 60 * 60


def _search_cache_path(cache_dir: Path | None, provider: str, query: str, media_type: str, limit: int) -> Path | None:
    if cache_dir is None:
        return None
    key = hashlib.sha256(f"{provider}|{query}|{media_type}|{limit}".encode("utf-8")).hexdigest()[:20]
    return cache_dir / f"search_{key}.json"


def _read_search_cache(path: Path | None) -> list[AssetCandidate] | None:
    if path is None or not path.is_file():
        return None
    try:
        if (time.time() - path.stat().st_mtime) > SEARCH_CACHE_SECONDS:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return [AssetCandidate(**item) for item in payload]
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _write_search_cache(path: Path | None, candidates: list[AssetCandidate]) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([asdict(item) for item in candidates], ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def search_scene(
    scene: ScenePlan,
    providers: Sequence[AssetProvider],
    *,
    profile: SideplotProfile | None = None,
    media_types: Sequence[str] | None = None,
    queries: Sequence[str] | None = None,
    limit_per_query: int = 6,
    cache_dir: Path | None = None,
) -> tuple[list[AssetCandidate], list[str]]:
    """Query the scene's own queries, most specific first, inside a fixed budget.

    The budget is what stops the widening, not an early exit: fallback queries
    often describe the subject better than the first one. Results are cached per
    query because the same subject is asked for shot after shot, and providers
    such as Pexels rate-limit repeat searches.
    """
    profile = profile or SIDELPLOT_PROFILE
    wanted = list(media_types or _media_types_for(scene, profile))
    asked = list(queries if queries is not None else scene.visual_queries)
    available = {provider.name: provider for provider in providers}
    found: list[AssetCandidate] = []
    errors: list[str] = []
    spent = 0
    for query in asked:
        for media_type in wanted:
            for name in _PROVIDER_ORDER.get(media_type, ()):  # type: ignore[union-attr]
                provider = available.get(name)
                if provider is None or media_type not in _PROVIDER_MEDIA.get(name, ()):
                    continue
                if spent >= _SEARCH_BUDGET:
                    break
                spent += 1
                path = _search_cache_path(cache_dir, name, query, media_type, limit_per_query)
                cached = _read_search_cache(path)
                if cached is not None:
                    found.extend(cached)
                    continue
                try:
                    results = list(provider.search(query, media_type=media_type, limit=limit_per_query))
                except Exception as error:  # provider outages must not stop the run
                    errors.append(f"{provider.name}:{query}:{type(error).__name__}")
                    continue
                _write_search_cache(path, results)
                found.extend(results)
    return found, errors


def _media_types_for(scene: ScenePlan, profile: SideplotProfile) -> list[str]:
    """Ask for the honest type first, then the acceptable fallbacks."""
    if scene.preferred_asset == "graphic":
        return ["image", "video"]
    if scene.preferred_asset == "image":
        return ["image", "video"]
    return ["video", "image"]


def _opens_black(path: Path, media_type: str) -> bool:
    """True when a clip starts on a black frame, which reads as a render fault."""
    if media_type != "video":
        return False
    import io

    from PIL import Image

    from pipeline.sideplot_media import run_command_bytes

    try:
        raw = run_command_bytes(
            ["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
            timeout=120,
        )
        with Image.open(io.BytesIO(raw)) as frame:
            grey = frame.convert("L")
            return sum(grey.getdata()) / float(frame.width * frame.height) < 10.0
    except Exception:
        return False


def acquire(
    scene: ScenePlan,
    providers: Sequence[AssetProvider],
    *,
    destination: Path,
    cache_dir: Path,
    asset_id: str,
    profile: SideplotProfile | None = None,
    seen_titles: set[str] | None = None,
    used_hashes: set[str] | None = None,
    used_identities: set[str] | None = None,
    rejected_identities: set[str] | None = None,
    force: bool = False,
    ledger: Any | None = None,
) -> ResolvedAsset:
    """Acquire one scene's assets using a shared, short-lived HTTP session."""
    import requests

    with requests.Session() as session:
        previous = [(provider, getattr(provider, "session", None)) for provider in providers if hasattr(provider, "session")]
        try:
            for provider, _ in previous:
                provider.session = session
            return _acquire(
                scene, providers, destination=destination, cache_dir=cache_dir, asset_id=asset_id,
                profile=profile, seen_titles=seen_titles, used_hashes=used_hashes,
                used_identities=used_identities, rejected_identities=rejected_identities, force=force,
                ledger=ledger,
            )
        finally:
            for provider, old_session in previous:
                provider.session = old_session


_MOOD_MIN_OVERLAP = 0.34


def _mood_is_relevant(candidate: AssetCandidate, profile: SideplotProfile) -> bool:
    """A mood-level fallback still has to share words with its query and score clearly above the floor."""
    query_tokens = _relevance_tokens(candidate.query)
    overlap = len(_relevance_tokens(candidate.title) & query_tokens) / len(query_tokens) if query_tokens else 0.0
    return overlap >= _MOOD_MIN_OVERLAP and candidate.score >= profile.min_candidate_score + 1.0


def _acquire(
    scene: ScenePlan,
    providers: Sequence[AssetProvider],
    *,
    destination: Path,
    cache_dir: Path,
    asset_id: str,
    profile: SideplotProfile | None = None,
    seen_titles: set[str] | None = None,
    used_hashes: set[str] | None = None,
    used_identities: set[str] | None = None,
    rejected_identities: set[str] | None = None,
    force: bool = False,
    ledger: Any | None = None,
) -> ResolvedAsset:
    """Choose, download and verify the best material for one scene.

    Subject queries are tried first. A mood-level query is only asked when the
    subject produced nothing usable, so a generic clip can never stand in for a
    real one while a real one exists.
    """
    profile = profile or SIDELPLOT_PROFILE
    specific = scene.visual_queries[:-1] if len(scene.visual_queries) > 1 else scene.visual_queries
    phases = [specific] if specific == scene.visual_queries else [specific, scene.visual_queries]
    used = used_identities or set()
    rejected = rejected_identities or set()
    errors: list[str] = []
    attempts: list[str] = []

    for queries in phases:
        candidates, found_errors = search_scene(
            scene, providers, profile=profile, queries=queries, cache_dir=cache_dir / "search" if cache_dir else None
        )
        errors.extend(found_errors)
        ranked = rank_candidates(scene, candidates, profile=profile, seen_titles=seen_titles or ())
        mood_query = scene.visual_queries[-1] if len(scene.visual_queries) > 1 else None
        viable = [
            item
            for item in ranked
            if item.score >= profile.min_candidate_score
            and item.identity not in used
            and item.identity not in rejected
            and (item.query != mood_query or _mood_is_relevant(item, profile))
        ]
        # Anything that matched a real subject outranks a mood-level match,
        # however well the mood result happens to score.
        viable.sort(key=lambda item: (item.query == mood_query, -item.score))
        for candidate in viable:
            try:
                path = _materialise(candidate, destination=destination, cache_dir=cache_dir, force=force)
            except Exception as error:
                attempts.append(f"{candidate.provider}:{type(error).__name__}")
                if rejected_identities is not None:
                    rejected_identities.add(candidate.identity)
                continue
            digest = file_hash(path)
            if used_hashes is not None and digest in used_hashes:
                attempts.append(f"{candidate.provider}:duplicate_bytes")
                if rejected_identities is not None:
                    rejected_identities.add(candidate.identity)
                continue
            phash = None
            if ledger is not None:
                from pipeline.sideplot_asset_ledger import perceptual_hash

                phash = perceptual_hash(path, candidate.media_type)
                if digest in ledger.recent_hashes() or ledger.is_similar(phash):
                    attempts.append(f"{candidate.provider}:recent_repeat")
                    if rejected_identities is not None:
                        rejected_identities.add(candidate.identity)
                    continue
            if _opens_black(path, candidate.media_type):
                attempts.append(f"{candidate.provider}:opens_on_black")
                if rejected_identities is not None:
                    rejected_identities.add(candidate.identity)
                continue
            try:
                media = _probe(path, candidate.media_type)
            except Exception:
                attempts.append(f"{candidate.provider}:undecodable")
                if rejected_identities is not None:
                    rejected_identities.add(candidate.identity)
                continue
            if not _is_usable(media, candidate.media_type):
                attempts.append(f"{candidate.provider}:no_decodable_streams")
                if rejected_identities is not None:
                    rejected_identities.add(candidate.identity)
                continue
            if ledger is not None:
                ledger.record(candidate.identity, digest, phash)
            if used_hashes is not None:
                used_hashes.add(digest)
            if used_identities is not None:
                used_identities.add(candidate.identity)
            if seen_titles is not None:
                seen_titles.add(" ".join(sorted(_tokens(candidate.title))))
            role = "graphic" if scene.preferred_asset == "graphic" else "illustrative"
            return ResolvedAsset(
                asset_id=asset_id,
                scene_id=scene.scene_id,
                path=path,
                media_type=candidate.media_type,
                role=role,
                provider=candidate.provider,
                title=candidate.title,
                license=candidate.license,
                author=candidate.author,
                source_url=candidate.url,
                page_url=candidate.page_url,
                provenance_note=candidate.provenance,
                query=candidate.query,
                score=candidate.score,
                reasons=candidate.reasons,
                media=media,
            )
        if viable:
            # The subject matched but every candidate was unusable, so widening
            # the query is the only remaining option.
            continue

    detail = f" (provider errors: {', '.join(sorted(set(errors))[:4])})" if errors else ""
    if attempts:
        raise LookupError(f"{scene.scene_id}: every ranked candidate was unusable ({', '.join(attempts)}){detail}")
    raise LookupError(
        f"{scene.scene_id}: no usable {scene.preferred_asset} found for {list(scene.visual_queries)}{detail}"
    )


def _materialise(candidate: AssetCandidate, *, destination: Path, cache_dir: Path, force: bool) -> Path:
    """Download once per provider identity into a shared cache, then copy out."""
    suffix = Path(urllib.parse.urlparse(candidate.url).path).suffix.lower()
    allowed = {".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp", ".mp3", ".wav", ".m4a", ".flac", ".ogg"}
    if suffix not in allowed:
        suffix = {"video": ".mp4", "image": ".jpg", "audio": ".mp3"}[candidate.media_type]
    cached = cache_dir / candidate.provider / f"{candidate.identity}{suffix}"
    if force:
        cached.unlink(missing_ok=True)
    if not cached.is_file() or cached.stat().st_size == 0:
        cached.unlink(missing_ok=True)
        download_verified_url(candidate.url, cached)
        cached.with_suffix(cached.suffix + ".json").write_text(
            json.dumps(
                {
                    "provider": candidate.provider,
                    "title": candidate.title,
                    "license": candidate.license,
                    "author": candidate.author,
                    "source_url": manifest_url(candidate.url),
                    "page_url": candidate.page_url,
                    "provenance": candidate.provenance,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / f"{candidate.provider}_{candidate.identity}{suffix}"
    if not target.is_file():
        target.write_bytes(cached.read_bytes())
    return target


def _is_usable(media: dict[str, Any], media_type: str) -> bool:
    """Reject a file that downloaded but carries nothing the renderer can use."""
    if not media.get("width") or not media.get("height"):
        return False
    return media_type != "video" or bool(media.get("duration_seconds"))


def _probe(path: Path, media_type: str) -> dict[str, Any]:
    if media_type == "image":
        from PIL import Image

        with Image.open(path) as image:
            return {"width": image.width, "height": image.height}
    media = probe_media(path)
    return {
        "width": media["width"],
        "height": media["height"],
        "duration_seconds": media["duration_seconds"],
        "video_codec": media["video_codec"],
    }


def generated_card(scene: ScenePlan, destination: Path, *, profile: SideplotProfile | None = None) -> ResolvedAsset:
    """Last-resort typographic card, labelled as generated rather than passed off.

    It must read as a deliberate title card, not as a missing frame, so it
    carries the shot's own subject and enough contrast to survive the render.
    """
    profile = profile or SIDELPLOT_PROFILE
    from PIL import Image, ImageDraw

    width, height = profile.width, profile.height
    image = Image.new("RGB", (width, height), "#344050")
    draw = ImageDraw.Draw(image)
    # Mid-tone gradient: a card must never read as a black or missing frame.
    for row in range(height):
        shade = int(54 + 44 * (row / height))
        draw.line([(0, row), (width, row)], fill=(shade, shade + 10, shade + 28))
    subject = scene.text_overlay or (scene.entities[0] if scene.entities else "") or " ".join(scene.narration.split()[:4])
    lines = _wrap_label(str(subject))[:3]
    longest = max(len(line) for line in lines) or 1
    font = _load_font(max(56, min(150, (width - 160) // max(1, longest))))
    line_height = int(font.size * 1.25)
    top = (height - line_height * len(lines)) // 2
    for index, line in enumerate(lines):
        box = draw.textbbox((0, 0), line, font=font)
        draw.text(((width - (box[2] - box[0])) // 2, top + index * line_height), line, font=font, fill="#f4f1ea")
        if index == 0:
            draw.line(
                [((width - (box[2] - box[0])) // 2, top + line_height - int(font.size * 0.18)), ((width + (box[2] - box[0])) // 2, top + line_height - int(font.size * 0.18))],
                fill="#8fa3bd",
                width=4,
            )
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, "JPEG", quality=92)
    return ResolvedAsset(
        asset_id=destination.stem,
        scene_id=scene.scene_id,
        path=destination,
        media_type="image",
        role="graphic",
        provider="generated",
        title=f"Generated card for {scene.scene_id}",
        license="created_by_sideplot",
        author="Sideplot",
        source_url="",
        provenance_note="No licensed material matched this shot; a typographic card was generated instead.",
        query="",
        generated=True,
        media={"width": width, "height": height},
    )


def _wrap_label(label: str, limit: int = 18) -> list[str]:
    words = str(label).split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) > limit and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _load_font(size: int) -> Any:
    from PIL import ImageFont

    for candidate in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    return ImageFont.load_default()


def search_authentic_audio(
    queries: Sequence[str], *, limit: int = 4, max_seconds: float = 180.0
) -> list[AssetCandidate]:
    """Look for real public-domain recordings that match the story's subject.

    Short items are preferred: the pipeline inserts a few seconds of a real
    recording, never a whole broadcast, so a usable excerpt is what matters.
    """
    provider = InternetArchiveProvider()
    found: dict[str, AssetCandidate] = {}
    for query in queries:
        if len(found) >= limit * 3:
            break
        try:
            for candidate in provider.search(query, media_type="audio", limit=limit):
                if rights_rejection(candidate):
                    continue
                if candidate.duration_seconds and candidate.duration_seconds > max_seconds:
                    continue
                found.setdefault(candidate.identity, candidate)
        except Exception:
            continue
    return sorted(
        found.values(), key=lambda item: (item.duration_seconds is None, item.duration_seconds or 0.0)
    )[:limit]


def is_on_topic(candidate: AssetCandidate, terms: Sequence[str]) -> bool:
    """True when the recording's own metadata names the story's subject."""
    haystack = f"{candidate.title} {candidate.page_url}".lower()
    return any(term and term.lower() in haystack for term in terms)
