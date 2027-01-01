"""Package a finished Sideplot run into a minimal, copy-ready upload folder.

The runner keeps every review artifact (qa_report, captions, cut review, ...) in
its own work directory. This module copies only what a person actually uploads
into the next free ``Video_N`` folder under ``Content/Sideplot/Videos``::

    Video_N/
      master.mp4     the finished video
      cover.jpg      the cover image
      metadata.txt   copy-ready YouTube Shorts and Instagram Reels fields

Guarantees:

* The upload folder holds exactly those three files. Review reports, captions
  and every other artifact stay in the work directory.
* ``metadata.txt`` is copy-ready: YouTube title/description/tags and Instagram
  caption/hashtags/alt text, with no channel handle inserted, the fiction
  disclosure preserved from the description, and every research source kept as a
  source/rights credit line.
* Every actual asset credit recorded in the run's ``asset_manifest.json``
  (author, source URL, license) is carried in both platform descriptions. A
  missing manifest is fine; an unreadable one stops the publish rather than
  dropping provenance. Unknown licenses are flagged, never invented.
* Existing ``Video_N`` folders are never overwritten and never deleted. The next
  number is always above every folder already present.
* The next number is reserved atomically (``mkdir`` without ``exist_ok``) so two
  concurrent runs can never claim the same folder.
* A failed publish removes only the folder it just reserved; it never touches a
  finished video or any other folder.

Usage::

    from pipeline.sideplot_upload import publish_upload

    upload = publish_upload(run_dir)  # -> C:/Yt_Videos/Sideplot/Video_7
"""

from __future__ import annotations

import json
import re
import shutil
import urllib.parse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pipeline.artifacts import atomic_write_text

__all__ = [
    "DEFAULT_PREFIX",
    "UPLOAD_FILES",
    "build_metadata_txt",
    "next_video_number",
    "publish_upload",
    "require_lane_gates",
    "reserve_upload_dir",
]

#: Folder-name prefix for upload folders (``Video_1``, ``Video_2``, ...).
DEFAULT_PREFIX = "Video"

#: Exactly the files an upload folder may contain.
UPLOAD_FILES = ("master.mp4", "cover.jpg", "metadata.txt")

#: Metadata keys that carry platform copy, in the order they are written.
_YOUTUBE_TITLE = "youtube_title"
_YOUTUBE_DESCRIPTION = "youtube_description"
_YOUTUBE_TAGS = "youtube_tags"
_INSTAGRAM_CAPTION = "instagram_caption"
_INSTAGRAM_HASHTAGS = "instagram_hashtags"
_INSTAGRAM_ALT_TEXT = "instagram_alt_text"

_FLAT_KEYS = (
    _YOUTUBE_TITLE,
    _YOUTUBE_DESCRIPTION,
    _YOUTUBE_TAGS,
    _INSTAGRAM_CAPTION,
    _INSTAGRAM_HASHTAGS,
    _INSTAGRAM_ALT_TEXT,
)

#: The fiction disclosure the planner writes into a fiction description. It is
#: preserved verbatim; this constant only documents what to look for.
FICTION_DISCLOSURE = "A work of fiction."

#: Licenses that mean the media is owned by the pipeline or supplied by the
#: operator, so there is no third party to credit. They are never printed as an
#: external rights claim.
_OWNED_LICENSES = frozenset(
    {
        "created_by_sideplot",
        "generated",
        "generated_bed",
        "generated_sfx",
        "local_library",
        "pipeline",
        "procedural",
        "procedurally_generated",
        "supplied_by_operator",
    }
)

#: Internal-only wording for an asset with no documented license (QA/reports).
#: It must never reach public copy; ``_strip_internal_lines`` enforces that.
UNKNOWN_LICENSE_NOTE = "license unknown - verify rights before publishing"

#: Verification/operator wording that is never valid in a public description.
_INTERNAL_COPY_RE = re.compile(
    r"verify rights|license unknown|licence unknown|unverified|needs? review|\bTODO\b|\bFIXME\b",
    re.IGNORECASE,
)

#: Reach/growth tags and latent "true story" claims that describe neither the
#: story nor the channel. They are filtered here, at the packaging boundary, so
#: every caller (generated, overridden or hand-authored copy) is covered. The
#: comparison is on a normalised slug/phrase, so case and separators do not
#: let a variant through.
_REACH_TAG_SLUGS = frozenset(
    {
        "viral", "viralvideo", "foryou", "foryoupage", "fyp", "fypage",
        "truestory", "trending", "explore", "explorepage", "growthhack",
    }
)
_REACH_TAG_PHRASES = frozenset({"true story", "viral", "for you", "fyp", "trending"})

#: Disclosure added only when the run's own asset manifest records illustrative
#: or reconstructed visual material. Never inferred from the topic or genre.
ILLUSTRATIVE_DISCLOSURE = "Visuals are illustrative."
_ILLUSTRATIVE_NOTE = re.compile(
    r"\b(illustrative|illustration|reconstructed|reconstruction|re.?creation|dramati[sz]ed)\b",
    re.IGNORECASE,
)


def _safe_url(value: Any, *, strip_query: bool = False) -> str:
    """Return a printable http(s) URL, or ``""`` when it is unsafe to print.

    Credentials, non-http schemes and control characters are rejected. Asset
    source URLs are stripped of query and fragment (matching the manifest's
    signed-URL protection); research links are preserved as authored.
    """
    text = str(value or "").strip()
    if not text or any(character.isspace() or ord(character) < 32 for character in text):
        return ""
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    if strip_query:
        return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))
    return text


def _asset_label(asset: Mapping[str, Any]) -> str:
    """A short, factual label for one manifest record (never an invented title)."""
    asset_id = str(asset.get("id") or "").strip()
    qualifiers = ", ".join(
        str(asset.get(key) or "").strip() for key in ("type", "role") if str(asset.get(key) or "").strip()
    )
    if asset_id and qualifiers:
        return f"{asset_id} ({qualifiers})"
    return asset_id or qualifiers or str(asset.get("title") or "").strip() or "Asset"


def _asset_credit_lines(assets: Sequence[Mapping[str, Any]] | None) -> list[str]:
    """Credit lines for third-party assets recorded in ``asset_manifest.json``.

    Generated/procedural media and operator-supplied media are not third-party
    credits and are skipped by their recorded license. Unknown or blank licenses
    never print a license (and are dropped without a url/author); QA flags them. Duplicate records are collapsed to one
    line.
    """
    lines: list[str] = []
    rights_seen: set[tuple[str, str, str, str]] = set()
    for asset in assets or []:
        if not isinstance(asset, Mapping):
            continue
        license_name = str(asset.get("license") or "").strip()
        author = str(asset.get("author") or "").strip()
        url = (
            _safe_url(asset.get("source_url"), strip_query=True)
            or _safe_url(asset.get("page_url"), strip_query=True)
            or _safe_url(asset.get("author_url"), strip_query=True)
        )
        unknown = not license_name or license_name.casefold() == "unknown"
        owned = license_name.casefold() in _OWNED_LICENSES
        if owned:
            continue
        # An unknown license is an internal QA matter, never public credit text.
        if not (url or author):
            continue
        note = str(asset.get("provenance_note") or "").strip()
        # The same source reused under two asset ids is one credit, not two.
        # Assets with no verifiable source keep their own line so every
        # unknown-license asset is still flagged.
        if url or author:
            rights_key = (url.casefold(), author.casefold(), license_name.casefold(), note.casefold())
            if rights_key in rights_seen:
                continue
            rights_seen.add(rights_key)
        parts = [_asset_label(asset)]
        if author:
            parts.append(author)
        if not unknown:
            parts.append(license_name)
        if note and note.casefold() != license_name.casefold():
            parts.append(note)
        if url:
            parts.append(url)
        lines.append("- " + " - ".join(parts))
    return _dedupe(lines)


def _dedupe(lines: Sequence[str]) -> list[str]:
    """Drop exact duplicate lines while keeping the first occurrence."""
    seen: set[str] = set()
    unique: list[str] = []
    for line in lines:
        key = line.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(line)
    return unique


def _as_list(value: Any) -> list[str]:
    """Normalise a tag list (or comma/space string) to a list of strings."""
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.replace(",", " ").split() if part.strip()]
    if isinstance(value, Sequence):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _tag_slug(tag: str) -> str:
    """Case/punctuation-insensitive form of a tag, with any leading ``#`` gone."""
    return re.sub(r"[^a-z0-9]+", "", str(tag).casefold())


def _is_reach_tag(tag: str, *, hashtag: bool = False) -> bool:
    """True for reach/growth filler or a latent factual claim in ``tag``."""
    slug = _tag_slug(tag)
    if not slug:
        return False
    if slug in _REACH_TAG_SLUGS:
        return True
    if hashtag:
        return False
    phrase = re.sub(r"[^a-z0-9]+", " ", str(tag).casefold()).strip()
    return phrase in _REACH_TAG_PHRASES


def _filter_reach_tags(tags: Sequence[str], *, hashtag: bool = False) -> list[str]:
    """Drop misleading reach tags, keeping the input order and duplicates."""
    kept: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        if _is_reach_tag(tag, hashtag=hashtag):
            continue
        key = _tag_slug(tag)
        if key in seen:
            continue
        seen.add(key)
        kept.append(tag)
    return kept


def _has_known_illustrative(assets: Sequence[Mapping[str, Any]] | None) -> bool:
    """True only when an asset is *recorded* as illustrative/reconstructed.

    A role of ``illustrative`` or a provenance note naming illustrative or
    reconstructed visual material is knowledge in the run's own manifest. An
    absent role, a generated bed, or a topic that merely sounds spooky is not.
    """
    for asset in assets or []:
        if not isinstance(asset, Mapping):
            continue
        if str(asset.get("role") or "").strip().casefold() == "illustrative":
            return True
        media_type = str(asset.get("type") or "").strip().casefold()
        if media_type not in {"video", "image"}:
            continue
        note = str(asset.get("provenance_note") or "").strip()
        if note and _ILLUSTRATIVE_NOTE.search(note):
            return True
    return False


def _with_disclosures(
    body: str,
    credit_lines: Sequence[str],
    *,
    fiction: bool,
    illustrative: bool,
) -> str:
    """Append only supported disclosures, before the rights credits.

    Existing disclosure text is preserved verbatim and never duplicated; a
    factual story (explicit or undeclared) never gains a fiction label here.
    """
    lines = [body] if body else []
    if fiction and FICTION_DISCLOSURE.casefold() not in body.casefold():
        lines.append(FICTION_DISCLOSURE)
    if illustrative and ILLUSTRATIVE_DISCLOSURE.casefold() not in body.casefold():
        lines.append(ILLUSTRATIVE_DISCLOSURE)
    if credit_lines:
        lines.append("Credits:\n" + "\n".join(credit_lines))
    return "\n\n".join(lines)


def _flat_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
    """Return the flat platform-copy mapping from a ``metadata.json`` payload.

    The runner stores the same flat mapping under every requested platform, so
    the first platform's mapping is the copy. For hand-authored payloads with
    distinct platform mappings, the first value for a key wins and later
    platforms only fill gaps. Top-level keys fill any remaining gaps.
    """
    flat: dict[str, Any] = {}
    platforms = metadata.get("platforms")
    if isinstance(platforms, Mapping):
        for value in platforms.values():
            if isinstance(value, Mapping):
                for key, item in value.items():
                    flat.setdefault(key, item)
    for key in _FLAT_KEYS:
        if key in metadata:
            flat[key] = metadata[key]
    return flat


def _section(title: str, body: str) -> str:
    """Render one labelled block with an underline, matching the house style."""
    return f"{title}\n{'=' * len(title)}\n{body.strip()}\n"


def build_metadata_txt(
    metadata: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]] | None = None,
    *,
    assets: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    """Render copy-ready YouTube and Instagram fields as plain text.

    ``metadata`` is either the runner's ``metadata.json`` payload (with a
    ``platforms`` mapping and ``research_sources``) or the flat copy mapping
    itself. ``sources`` overrides the payload's ``research_sources`` when given.
    ``assets`` is the runner's ``asset_manifest.json`` record list; each
    verifiable third-party credit is appended to both platform descriptions so
    copying only one description still carries the rights information.

    No channel handle is written. Disclosures are added only on evidence: the
    fiction line when the payload explicitly declares ``fiction: true`` (or is
    already present in the copy, preserved verbatim), and the illustrative line
    only when the asset manifest records illustrative material. Misleading reach
    tags are filtered from both platform tag lists. Every research source is
    kept as a source/rights credit so provenance survives into the upload.
    """
    flat = _flat_metadata(metadata)
    if sources is None:
        sources = metadata.get("research_sources") or []

    youtube_tags = ", ".join(_filter_reach_tags(_as_list(flat.get(_YOUTUBE_TAGS))))
    instagram_hashtags = " ".join(
        _filter_reach_tags(_as_list(flat.get(_INSTAGRAM_HASHTAGS)), hashtag=True)
    )
    youtube_body = str(flat.get(_YOUTUBE_DESCRIPTION) or "").strip()
    instagram_body = str(flat.get(_INSTAGRAM_CAPTION) or "").strip()
    has_platform_copy = bool(youtube_body or instagram_body)

    # Only an explicit declaration adds the fiction disclosure here; a guessed
    # genre never does, and nothing here ever removes a disclosure the author
    # wrote. The illustrative line is likewise tied to manifest evidence only.
    declared_fiction = metadata.get("fiction") is True
    illustrative = _has_known_illustrative(assets)

    # Credits ride with the copy that gets pasted: both platforms carry the
    # same factual asset credits, so neither description is incomplete alone.
    asset_credits = _asset_credit_lines(assets)
    if has_platform_copy:
        youtube_body = _with_disclosures(
            youtube_body, asset_credits, fiction=declared_fiction, illustrative=illustrative
        )
        instagram_body = _with_disclosures(
            instagram_body, asset_credits, fiction=declared_fiction, illustrative=illustrative
        )

    parts = [
        "YOUTUBE SHORTS\n==============",
        _section("TITLE", str(flat.get(_YOUTUBE_TITLE) or "").strip()),
        _section("DESCRIPTION", youtube_body),
        _section("TAGS", youtube_tags),
        "INSTAGRAM REELS\n================",
        _section("CAPTION", instagram_body),
        _section("HASHTAGS", instagram_hashtags),
        _section("ALT TEXT", str(flat.get(_INSTAGRAM_ALT_TEXT) or "").strip()),
    ]

    credit_lines = _credit_lines(sources)
    if asset_credits and not has_platform_copy:
        # No platform copy exists to carry the credits; give them their own
        # section rather than dropping them.
        credit_lines = asset_credits + credit_lines
    if credit_lines:
        parts.append(_section("SOURCE / RIGHTS CREDIT", "\n".join(credit_lines)))

    text = "\n".join(part.rstrip() for part in parts)
    return _strip_internal_lines(text).rstrip() + "\n"


def _strip_internal_lines(text: str) -> str:
    """Drop any line carrying internal verification wording from public text."""
    return "\n".join(line for line in text.split("\n") if not _INTERNAL_COPY_RE.search(line))


def _credit_lines(sources: Sequence[Mapping[str, Any]]) -> list[str]:
    """One credit line per source: title, url and note, in a stable order."""
    lines: list[str] = []
    for item in sources:
        if not isinstance(item, Mapping):
            continue
        title = str(item.get("title") or item.get("name") or "Source").strip()
        url = _safe_url(item.get("url") or item.get("page_url"))
        note = str(item.get("note") or "").strip()
        line = f"- {title}"
        if url:
            line += f" - {url}"
        if note:
            line += f" ({note})"
        lines.append(line)
    return _dedupe(lines)


def next_video_number(videos_root: str | Path, *, prefix: str = DEFAULT_PREFIX) -> int:
    """Return the next free ``Video_N`` number above every existing folder.

    Non-numeric folders and files are ignored, so an existing user library with
    unrelated names is left alone. The result is always ``>= 1``.
    """
    root = Path(videos_root)
    highest = 0
    if root.is_dir():
        stem = f"{prefix}_"
        for child in root.iterdir():
            if not child.is_dir() or not child.name.startswith(stem):
                continue
            suffix = child.name[len(stem):]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
    return highest + 1


def reserve_upload_dir(
    videos_root: str | Path, *, prefix: str = DEFAULT_PREFIX
) -> Path:
    """Atomically reserve and return the next free ``Video_N`` folder.

    ``mkdir`` without ``exist_ok`` is the reservation: if two runs pick the same
    number, only one succeeds and the other retries with the next number. This
    never overwrites an existing folder.
    """
    root = Path(videos_root)
    root.mkdir(parents=True, exist_ok=True)
    while True:
        candidate = root / f"{prefix}_{next_video_number(root, prefix=prefix)}"
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            # Another run reserved this number first; try the next one.
            continue


def _require_copied(copied: Path, record) -> None:
    """The uploaded copy must be the QA-verified bytes; a mismatch aborts the upload."""
    from pipeline.qa.admission import file_matches
    from pipeline.qa.gates import PublishBlocked

    if not file_matches(copied, record):
        raise PublishBlocked(f"{copied.name} changed while it was copied for upload")


def _load_asset_manifest(run_path: Path) -> list[Mapping[str, Any]] | None:
    """Return the run's ``asset_manifest.json`` records, or ``None`` if absent.

    A missing manifest is normal for older or hand-built runs. A manifest that
    exists but cannot be read is a provenance error: publishing without its
    credits would silently drop rights information, so it raises instead.
    """
    path = run_path / "asset_manifest.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"asset_manifest.json is not valid JSON: {error}") from error

    if isinstance(payload, Mapping):
        assets = payload.get("assets", [])
    elif isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
        assets = payload
    else:
        raise ValueError("asset_manifest.json must be an object with an 'assets' list")

    if assets is None:
        return []
    if not isinstance(assets, Sequence) or isinstance(assets, (str, bytes, bytearray)):
        raise ValueError("asset_manifest.json 'assets' must be a list")
    return [asset for asset in assets if isinstance(asset, Mapping)]


#: Lane gates a slim render-only QA report is not allowed to skip at admission.
REQUIRED_LANE_GATES = ("content", "claims", "story_timing")
_STORY_TIMING_IDS = frozenset({"story_timing", "first_two_seconds"})


def require_lane_gates(run_dir: str | Path) -> None:
    """Refuse admission unless the QA report ran the full Sideplot lane gates."""
    from pipeline.qa.gates import PublishBlocked, QaReport, Status

    try:
        report = QaReport.load(Path(run_dir) / "qa_report.json")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise PublishBlocked("QA report missing or invalid") from exc
    present = {result.gate_id for result in report.results}
    missing = []
    if "content" not in present:
        missing.append("content")
    if "claims" not in present:
        missing.append("claims")
    if not (present & _STORY_TIMING_IDS):
        missing.append("story_timing")
    if missing:
        raise PublishBlocked(
            "QA report is missing lane gates required for export: " + ", ".join(missing)
        )
    blocking = [
        result.gate_id
        for result in report.results
        if result.gate_id in {"content", "claims", *_STORY_TIMING_IDS}
        and (result.status == Status.ERROR or (result.status == Status.FAIL and result.blocks_publish))
    ]
    if blocking:
        raise PublishBlocked("lane gates block export: " + ", ".join(blocking))


def _require_lane_gates(run_path: Path) -> None:
    require_lane_gates(run_path)


def _require_ready_build(run_path: Path) -> None:
    """Refuse unless ``build_report.json`` says the run finished READY_FOR_REVIEW.

    TEST_ONLY_RENDER, FAILED_QA and FAILED_STAGE runs are reviewable but never
    uploadable, even when their QA report happens to read clean.
    """
    from pipeline.qa.gates import PublishBlocked

    path = run_path / "build_report.json"
    try:
        status = json.loads(path.read_text(encoding="utf-8")).get("status")
    except (OSError, ValueError, AttributeError) as error:
        raise PublishBlocked("build report missing or unreadable; the run did not finish") from error
    if status != "READY_FOR_REVIEW":
        raise PublishBlocked(f"build status is {status!r}, not READY_FOR_REVIEW")


def publish_upload(
    run_dir: str | Path,
    videos_root: str | Path | None = None,
    *,
    metadata: Mapping[str, Any] | None = None,
    prefix: str = DEFAULT_PREFIX,
) -> Path:
    """Copy a finished run into the next ``Video_N`` upload folder.

    ``run_dir`` must hold ``master.mp4``, ``cover.jpg`` and (unless ``metadata``
    is supplied) ``metadata.json``. When ``asset_manifest.json`` is present its
    recorded asset credits are carried into ``metadata.txt``; when it is absent
    the upload keeps the research-source credits only. ``videos_root`` defaults
    to the Sideplot channel export directory.

    Returns the created folder. On any failure the just-reserved folder is
    removed and the error is re-raised; no existing folder is ever touched.
    """
    from core.paths import channel_export_dir

    run_path = Path(run_dir)
    master = run_path / "master.mp4"
    cover = run_path / "cover.jpg"
    if not master.is_file():
        raise FileNotFoundError(f"master.mp4 not found in {run_path}")
    if not cover.is_file():
        raise FileNotFoundError(f"cover.jpg not found in {run_path}")

    # Queue admission, independent of strict QA: the build must have finished
    # as READY_FOR_REVIEW, and the QA report must be present, readable,
    # non-blocking, and must match master.mp4's exact bytes.
    from pipeline.qa.admission import deliverable_record, require_admission, require_deliverable

    _require_ready_build(run_path)
    require_admission(run_path, master)
    _require_lane_gates(run_path)
    # Every file the upload ships or builds from is re-checked against its QA record before it is read or copied.
    master_record = require_deliverable(run_path, "master.mp4", master)
    cover_record = require_deliverable(run_path, "cover.jpg", cover)
    if metadata is None:
        metadata_path = run_path / "metadata.json"
        if not metadata_path.is_file():
            raise FileNotFoundError(f"metadata.json not found in {run_path}")
        require_deliverable(run_path, "metadata.json", metadata_path)
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    manifest_path = run_path / "asset_manifest.json"
    if manifest_path.is_file() or deliverable_record(run_path, "asset_manifest.json") is not None:
        require_deliverable(run_path, "asset_manifest.json", manifest_path)

    assets = _load_asset_manifest(run_path)

    root = Path(videos_root) if videos_root is not None else channel_export_dir("Sideplot")
    upload = reserve_upload_dir(root, prefix=prefix)
    try:
        shutil.copy2(master, upload / "master.mp4")
        _require_copied(upload / "master.mp4", master_record)
        shutil.copy2(cover, upload / "cover.jpg")
        _require_copied(upload / "cover.jpg", cover_record)
        atomic_write_text(upload / "metadata.txt", build_metadata_txt(metadata, assets=assets))
    except Exception:
        # Remove only the folder this call reserved; never delete user data.
        shutil.rmtree(upload, ignore_errors=True)
        raise

    unexpected = sorted(
        child.name for child in upload.iterdir() if child.name not in UPLOAD_FILES
    )
    if unexpected:
        # Defensive: an upload folder holds exactly the three required files.
        shutil.rmtree(upload, ignore_errors=True)
        raise RuntimeError(f"upload folder has unexpected files: {unexpected}")
    return upload
