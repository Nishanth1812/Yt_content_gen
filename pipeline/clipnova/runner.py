"""ClipNova pipeline orchestration — from manifest URLs to rendered clips.

Generate-only: downloads clip URLs, stages them, detects highlights,
writes AI commentary voiceovers, renders vertical clips, and writes
metadata. It never uploads anything.
"""

import json
import time
import hashlib
import os
import shutil
import tempfile
import sys
import ctypes
import subprocess
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Mapping, Sequence

from core.run_lock import run_lock
from core.config import PipelineConfig
from core.paths import channel_export_dir

from pipeline.artifacts import LEGACY_MANIFEST_FILENAME, ContentLayout, atomic_write_json
from pipeline.run_state import MANIFEST_FILENAME, RunState, RunStateError
from pipeline.stage_executor import execute_stage

from .commentary import generate_commentary_script, save_commentary
from .download import DownloadError, download_clip
from .fetch import FetchError, fetch_trending_sources
from .highlights import (
    HighlightWindow,
    detect_highlights_from_audio,
    load_highlight_windows,
    save_highlight_windows,
)
from .metadata import (
    ClipMetadata,
    ViralMetadataGenerator,
    save_metadata,
    save_metadata_text,
)
from .models import ClipSource
from .providers.local import LocalClipProvider
from .qa import clipnova_deliverables, clipnova_gate, narration_fits_edit, package_files, validate_clipnova_output
from pipeline.qa.admission import file_matches
from pipeline.qa.gates import GateContext, GateResult, QaReport, Status, run_gates, finalize_qa_report


def _audio_duration(path: Path) -> float:
    """Measure an audio file's duration in seconds with the project's existing probe.

    Fails closed: an unknown (0.0) duration raises instead of passing the gate.
    """
    from pipeline.audio.mixdown import _probe_duration

    duration = float(_probe_duration(Path(path)))
    if duration <= 0:
        raise ValueError(f"Audio duration could not be measured for {path}")
    return duration


def _narration_sidecar(voiceover_path: Path) -> Path:
    """Where the synthesis-reported narration length is kept next to the voiceover."""
    return voiceover_path.with_suffix(".duration.json")


def _recorded_narration_seconds(voiceover_path: Path) -> float:
    """Narration length recorded at synthesis time; probed only when no record exists.

    Fails closed: a zero or missing duration raises, which the gate reports as an error.
    """
    sidecar = _narration_sidecar(voiceover_path)
    if sidecar.is_file():
        seconds = float(json.loads(sidecar.read_text(encoding="utf-8"))["seconds"])
        if seconds <= 0:
            raise ValueError("voiceover synthesis reported no duration")
        return seconds
    return _audio_duration(voiceover_path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


class ExportError(OSError):
    """Export could not be safely published."""


def _rename_no_replace(source: Path, destination: Path) -> None:
    if sys.platform == 'win32':
        try:
            os.rename(source, destination)
        except OSError as exc:
            raise ExportError(f'Atomic export rename failed: {exc}') from exc
        return
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform.startswith('linux'):
            rename = libc.renameat2
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            args = (-100, os.fsencode(source), -100, os.fsencode(destination), 1)
        elif sys.platform == 'darwin':
            rename = libc.renamex_np
            rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            args = (os.fsencode(source), os.fsencode(destination), 4)
        else:
            raise ExportError(f'Atomic no-replace export unavailable on {sys.platform}')
        rename.restype = ctypes.c_int
        if rename(*args) != 0:
            code = ctypes.get_errno()
            raise ExportError(f'Atomic no-replace export failed: {os.strerror(code)}')
    except (AttributeError, OSError) as exc:
        if isinstance(exc, ExportError):
            raise
        raise ExportError(f'Atomic no-replace export unavailable: {exc}') from exc


def _evidence_records(sources: dict[str, Path], evidence) -> dict[str, dict]:
    """The QA record for every delivered file. A missing or mismatched entry refuses the export."""
    records: dict[str, dict] = {}
    for name, source in sources.items():
        record = evidence.get(name) if isinstance(evidence, Mapping) else None
        if (not isinstance(record, Mapping) or record.get('path') != str(source)
                or not isinstance(record.get('sha256'), str) or not isinstance(record.get('size'), int)):
            raise ValueError(f'Missing QA evidence for {name}')
        records[name] = dict(record)
    return records


def _export_folder_names(run_id: str, stem: str, qa_attempt: int) -> list[str]:
    """Folder names one output may be exported to, in order.

    The first export takes ``<run>_<stem>``. A re-export after the QA stage was re-run (a later QA attempt)
    takes ``<run>_<stem>_a<attempt>``. Each earlier export stays where it is: it is superseded, never replaced.
    """
    base = f"{run_id}_{stem}"
    return [base] + [f"{base}_a{attempt}" for attempt in range(2, max(qa_attempt, 1) + 1)]


def _folder_matches(folder: Path, sources: dict[str, Path], records: dict[str, dict]) -> bool:
    return (folder.is_dir() and {p.name for p in folder.iterdir()} == set(sources)
            and all(file_matches(folder / name, records[name]) for name in sources))


def _export_output(video: Path, evidence, folders: Sequence[str] | None = None) -> Path:
    """Export the three QA-verified files of one output, or nothing.

    Every file is re-hashed against its QA record immediately before staging, and
    each staged copy is hashed again before it is published. ``folders`` lists the
    names to try in order: an existing export that matches the evidence is reused; an
    existing export that differs is kept and the next name is tried. Nothing is ever
    replaced or deleted. Any mismatch raises and leaves no staging directory behind.
    """
    video = Path(video)
    parent = channel_export_dir('ClipNova')
    parent.mkdir(parents=True, exist_ok=True)
    names = list(folders) if folders else [video.stem]
    sources = package_files(video)
    for name, source in sources.items():
        if not source.is_file():
            raise ValueError(f'Missing export file: {source.name}')
    records = _evidence_records(sources, evidence)
    for name, source in sources.items():
        if not file_matches(source, records[name]):
            raise ValueError(f'QA hash mismatch for {name}: {source}')
    for folder in names:
        destination = parent / folder
        if destination.exists():
            if _folder_matches(destination, sources, records):
                return destination
            continue  # a different finished export: keep it and try the next name
        _publish_export(sources, records, parent, destination)
        return destination
    raise ValueError(f'Export destination differs or contains extra files: {parent / names[-1]}')


def _publish_export(sources: dict[str, Path], records: dict[str, dict], parent: Path, destination: Path) -> None:
    staged = Path(tempfile.mkdtemp(prefix=f'.{destination.name}.', dir=parent))
    try:
        for name, source in sources.items():
            shutil.copyfile(source, staged / name)
        for name in sources:
            if not file_matches(staged / name, records[name]):
                raise ValueError(f'Export hash mismatch for {name}')
        _rename_no_replace(staged, destination)
    finally:
        if staged.exists():
            shutil.rmtree(staged)


from .render import create_viral_gaming_clip
from .retrieval import StagedClip, run_ingestion, write_report
from .sources import ClipListError, load_clip_list
from .thumbnail import extract_clip_thumbnail, generate_thumbnail_variants
from .used_clips import load_used_clip_keys, record_used_clip
from .voiceover import synthesize_voiceover

CLIPNOVA_STAGES = ("fetch", "ingest", "highlights", "commentary", "render", "package", "qa")
CLIPNOVA_LANE = "clipnova"
# Bump when a stage's output changes for the same inputs, so stale checkpoints rerun.
CLIPNOVA_RUN_STATE_VERSION = 1
SOURCES_FILENAME = "clip_sources.json"
INGESTED_FILENAME = "ingested.json"
SOURCE_HASHES_KEY = "source_hashes"  # run metadata: clip_id -> {path, sha256} of each local source
EXPORTS_KEY = "exports"  # run metadata: output stem -> export folder names, oldest first
_REFUSED_SOURCE = "Source clip {clip_id} changed since this run started; start a new run"


class _QaFailed(RuntimeError):
    """The QA verdict is a failure. The report stays on disk; the QA stage is recorded as failed."""


def _cfg(config, name: str, default):
    return getattr(config, name, default)


def _file_sha256_or_none(path: Path) -> str | None:
    try:
        return _sha256(path)
    except OSError:
        return None


def _global_inputs() -> dict:
    return {"pipeline_version": CLIPNOVA_RUN_STATE_VERSION}


def _commentary_route(provider: str) -> str:
    """'ai' when commentary.py calls the text model, otherwise 'template'. Mirrors its key choice; the key is never recorded."""
    if provider == "openrouter":
        key = os.getenv("OPENROUTER_API_KEY") or os.getenv("GEMINI_API_KEY")
    else:
        key = os.getenv("GROQ_API_KEY")
    return "ai" if key else "template"


def _trending_sources() -> list[str]:
    """Which discovery sites a trending fetch will query. Only the names are recorded, never the credentials."""
    sources = []
    if os.getenv("YOUTUBE_API_KEY", "").strip():
        sources.append("youtube")
    if os.getenv("TWITCH_CLIENT_ID", "").strip() and os.getenv("TWITCH_CLIENT_SECRET", "").strip():
        sources.append("twitch")
    return sources


def _stage_inputs(config, clip_list_path: Path | None) -> dict[str, dict]:
    """Per-stage inputs: only the values that stage's output depends on. Never keys or raw objects."""
    provider = str(_cfg(config, "clipnova_commentary_provider", "openrouter"))
    if clip_list_path is not None:
        fetch = {"source": "clip_list", "clip_list_sha256": _file_sha256_or_none(Path(clip_list_path))}
    else:
        fetch = {
            "source": "trending",
            "sites": _trending_sources(),
            "max_clips": int(_cfg(config, "clipnova_max_clips", 1)),
            "max_source_minutes": int(_cfg(config, "clipnova_max_source_minutes", 30)),
            "region": str(_cfg(config, "clipnova_region", "US")),
        }
    resolution = list(_cfg(config, "target_resolution", (1080, 1920)))
    return {
        "fetch": fetch,
        "ingest": {},
        "highlights": {
            "min_duration": float(_cfg(config, "clipnova_min_highlight_duration", 15.0)),
            "max_duration": float(_cfg(config, "clipnova_max_highlight_duration", 30.0)),
            "max_highlights": int(_cfg(config, "clipnova_max_highlights", 1)),
        },
        "commentary": {
            "enabled": bool(_cfg(config, "clipnova_enable_commentary", True)),
            "energy_threshold": float(_cfg(config, "clipnova_highlight_energy_threshold", 1.5)),
            "provider": provider,
            "route": _commentary_route(provider),
            "voice": str(_cfg(config, "clipnova_commentary_voice", "en-US-ChristopherNeural")),
        },
        "render": {
            "game_audio_volume": float(_cfg(config, "clipnova_game_audio_volume", 0.25)),
            "voice_volume": float(_cfg(config, "clipnova_commentary_volume", 1.0)),
            "max_duration": float(_cfg(config, "clipnova_max_clip_seconds", 30.0)),
            "target_resolution": resolution,
        },
        "package": {},
        "qa": {
            "max_duration": float(_cfg(config, "clipnova_max_clip_seconds", 30.0)),
            "target_resolution": resolution,
        },
    }


def _run_roots(paths: Mapping[str, Path]) -> dict[str, Path]:
    """Named roots for artifact locations; every recorded artifact lives under one of these."""
    return {"scripts": paths["scripts"], "assets": paths["assets"], "final": paths["final"]}


def _read_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _source_record(source: ClipSource) -> dict:
    return {
        "clip_id": source.clip_id,
        "local_path": str(source.local_path) if source.local_path else None,
        "download_url": source.download_url,
        "title": source.title,
        "game": source.game,
        "tags": list(source.tags),
    }


def _source_from_record(record: Mapping) -> ClipSource:
    local = record.get("local_path")
    return ClipSource(
        clip_id=str(record["clip_id"]),
        local_path=Path(local) if local else None,
        download_url=str(record.get("download_url") or ""),
        title=str(record.get("title") or ""),
        game=str(record.get("game") or ""),
        tags=tuple(str(tag) for tag in record.get("tags") or ()),
    )


def _load_sources(path: Path) -> list[ClipSource]:
    return [_source_from_record(item) for item in _read_json(path)["sources"]]


def _staged_record(staged: StagedClip, assets: Path) -> dict:
    relative = staged.path.resolve().relative_to(assets.resolve()).as_posix()
    return {
        **_source_record(staged.clip),
        "path": relative,
        "sha256": staged.sha256,
        "bytes": staged.bytes_copied,
        "status": staged.status,
    }


def _load_staged(path: Path, assets: Path) -> list[StagedClip]:
    return [
        StagedClip(
            clip=_source_from_record(item),
            path=assets / item["path"],
            sha256=str(item["sha256"]),
            bytes_copied=int(item["bytes"]),
            status=str(item["status"]),
        )
        for item in _read_json(path)["clips"]
    ]


def _local_source_hashes(staged_items: Sequence[StagedClip]) -> dict[str, dict]:
    """clip_id -> {path, sha256} for each local source the run took (downloaded clips are not checked)."""
    return {
        item.clip.clip_id: {"path": str(item.clip.local_path), "sha256": item.sha256}
        for item in staged_items
        if item.clip.local_path is not None and not item.clip.download_url
    }


_UNVERIFIED_SOURCE = "source identity cannot be verified: {reason}; start a new run"


def _ingest_was_completed(stored: RunState) -> bool:
    """True when the ingest stage records completed artifacts. False when it was never run, failed or was invalidated."""
    if not stored.has_stage("ingest"):
        return False
    try:
        stored.artifact_paths("ingest")
    except RunStateError:
        return False
    return True


def _refuse_changed_source(stored: RunState) -> None:
    """Guard for a resume: refuse when a local source clip changed since the run took it. Runs before any write.

    The hashes are kept in run metadata, so a corrupted ingest record cannot hide a change. A run whose metadata
    predates them is judged by its ingest record instead, and fails closed when that record is missing or corrupt,
    because the identity of the clips it was built from can then no longer be verified. A run whose ingest was
    never completed holds nothing reusable from a source, so it is not refused. A missing source is not refused
    when its hash is recorded: the run already owns its staged copy.
    """
    recorded = stored.metadata.get(SOURCE_HASHES_KEY)
    if recorded is None:
        if not _ingest_was_completed(stored):
            return
        if not stored.stage_is_intact("ingest"):
            raise ValueError(_UNVERIFIED_SOURCE.format(reason="the ingest record is missing or changed"))
        recorded = {}
        for record in _read_json(stored.artifact_paths("ingest")[0])["clips"]:
            if record.get("download_url") or not record.get("local_path"):
                continue
            if not record.get("sha256"):
                raise ValueError(_UNVERIFIED_SOURCE.format(reason=f"no digest recorded for {record['clip_id']}"))
            recorded[record["clip_id"]] = {"path": record["local_path"], "sha256": record["sha256"]}
    for clip_id, entry in recorded.items():
        source = Path(entry["path"])
        if source.is_file() and _sha256(source) != entry["sha256"]:
            raise ValueError(_REFUSED_SOURCE.format(clip_id=clip_id))


def _legacy_ingest_digests(scripts: Path) -> dict[str, str]:
    """clip_id -> sha256 from the legacy ingestion report. A missing or unreadable report fails closed."""
    report_path = scripts / "ingestion_report.json"
    if not report_path.is_file():
        raise ValueError(_UNVERIFIED_SOURCE.format(reason="the legacy ingestion report is missing"))
    try:
        report = _read_json(report_path)
        return {str(item["clip_id"]): str(item["sha256"]) for item in [*report["accepted"], *report["skipped"]]}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(_UNVERIFIED_SOURCE.format(reason="the legacy ingestion report is unreadable")) from error


def _refuse_changed_legacy_source(paths: Mapping[str, Path], legacy: dict | None) -> None:
    """Refuse a legacy (pre-v2) run whose local sources are changed or cannot be verified. Read-only: runs before any migration.

    ``load_or_create`` migrates a legacy manifest without calling the guard, so this is the only check for that
    case. The evidence is the digest each clip was ingested with, recorded in the legacy ingestion report. The check
    fails closed: a missing or unreadable report, a local clip with no recorded digest, or a local clip whose file is
    gone refuses the resume before anything is written. A trending run has no local clips and nothing to check.
    """
    if legacy is None:
        return
    inputs = legacy.get("inputs")
    clip_list = inputs.get("clip_list_path") if isinstance(inputs, dict) else None
    if not clip_list:
        return
    try:
        sources = load_clip_list(Path(clip_list), allow_local_paths=True)
    except (OSError, ValueError) as error:
        raise ValueError(_UNVERIFIED_SOURCE.format(reason=f"the legacy clip list is unreadable ({error})")) from error
    local = [source for source in sources if not source.download_url and source.local_path is not None]
    if not local:
        return
    digests = _legacy_ingest_digests(paths["scripts"])
    for source in local:
        digest = digests.get(source.clip_id)
        if digest is None:
            raise ValueError(_UNVERIFIED_SOURCE.format(reason=f"no digest recorded for {source.clip_id}"))
        if not source.local_path.is_file():
            raise ValueError(_UNVERIFIED_SOURCE.format(reason=f"{source.clip_id} is missing"))
        if _sha256(source.local_path) != digest:
            raise ValueError(_REFUSED_SOURCE.format(clip_id=source.clip_id))


def _remember_source_hashes(state: RunState, staged_items: Sequence[StagedClip]) -> None:
    """Keep the local source hashes in run metadata, merged with earlier ones. Never a fingerprint."""
    current = _local_source_hashes(staged_items)
    recorded = state.metadata.get(SOURCE_HASHES_KEY, {})
    if any(recorded.get(clip_id) != entry for clip_id, entry in current.items()):
        state.set_metadata(SOURCE_HASHES_KEY, {**recorded, **current})


def _record_export(state: RunState, stem: str, folder: str) -> None:
    """Record every export folder of one output in run metadata, oldest first. Superseded folders stay listed."""
    exports = state.metadata.get(EXPORTS_KEY, {})
    history = list(exports.get(stem, []))
    if folder not in history:
        history.append(folder)
        state.set_metadata(EXPORTS_KEY, {**exports, stem: history})


def _own_copy(item: StagedClip, staged_dir: Path) -> StagedClip:
    """Copy a shared working file into the run's own folder and verify the copy against its source hash.

    The shared working copy is a content-addressed cache that other runs reuse, so the run records its own copy.
    """
    staged_dir.mkdir(parents=True, exist_ok=True)
    target = staged_dir / item.path.name
    if not (target.is_file() and _sha256(target) == item.sha256):
        shutil.copyfile(item.path, target)
        if _sha256(target) != item.sha256:
            raise RuntimeError(f"{item.clip.clip_id}: run copy does not match its source hash")
    return replace(item, path=target)


def _record_stage_failure(state: RunState, name: str, reason: str) -> None:
    """Record a failed attempt of ``name`` with a fresh attempt, as the executor would."""
    state.begin_stage(name)
    state.fail_stage(name, reason)


@dataclass(frozen=True)
class ClipNovaRunResult:
    """A QA report covers media gates only; consumers must also require status complete."""
    run_id: str
    manifest_path: Path  # the v2 run state (run_state.json); a legacy manifest.json is migrated into it
    ingested: int
    downloaded: int
    highlights: int
    commentary: int = 0
    rendered: int = 0
    final_videos_dir: Path = None  # type: ignore[assignment]
    reports_dir: Path = None  # type: ignore[assignment]
    total_processing_time: float = 0.0
    passed_qa: bool = False
    status: str = "failed"
    reason: str = ""

    @property
    def success(self) -> bool:
        return self.status == "complete"


class ClipNovaRunner:
    """Orchestrates download → stage → highlight → commentary → render → metadata."""

    def __init__(
        self,
        content_root: str | Path | None = None,
        config: PipelineConfig | None = None,
        run_id: str | None = None,
    ):
        self.content_root = Path(content_root or PipelineConfig.content_root)
        self.config = config or PipelineConfig
        self.run_id = run_id or datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    def _resolve_downloads(
        self, sources: Sequence[ClipSource], incoming_dir: Path
    ) -> tuple[list[ClipSource], list[dict]]:
        """Download URL-backed clips; keep already-local clips as-is."""
        resolved: list[ClipSource] = []
        issues: list[dict] = []
        for source in sources:
            if not source.needs_download:
                resolved.append(source)
                continue
            try:
                path = download_clip(source, incoming_dir)
                resolved.append(
                    ClipSource(
                        clip_id=source.clip_id,
                        local_path=path,
                        title=source.title,
                        game=source.game,
                        tags=source.tags,
                        download_url=source.download_url,
                    )
                )
            except DownloadError as exc:
                issues.append({"clip_id": source.clip_id, "message": str(exc)})
        return resolved, issues

    def run(self, clip_list_path: Path | None = None) -> ClipNovaRunResult:
        started = time.time()
        layout = ContentLayout(self.content_root)
        run_paths = layout.ensure_run(self.run_id)
        run_dir = run_paths["final"]
        qa_path = run_dir / "qa_report.json"
        resuming = (run_dir / MANIFEST_FILENAME).is_file() or (run_dir / LEGACY_MANIFEST_FILENAME).is_file()
        try:
            _refuse_changed_legacy_source(run_paths, RunState.peek_legacy(run_dir, lane=CLIPNOVA_LANE))
            previous = RunState.peek(run_dir, lane=CLIPNOVA_LANE, roots=_run_roots(run_paths))
            if previous:
                _refuse_changed_source(previous)
        except (ValueError, OSError) as error:
            print(f"      [ERROR] {error}")
            return self._empty_result(layout, started, reason=str(error))
        with run_lock(run_dir):
            try:
                _refuse_changed_legacy_source(run_paths, RunState.peek_legacy(run_dir, lane=CLIPNOVA_LANE))
                state = RunState.load_or_create(
                    run_dir,
                    lane=CLIPNOVA_LANE,
                    inputs=_global_inputs(),
                    stage_inputs=_stage_inputs(self.config, clip_list_path),
                    roots=_run_roots(run_paths),
                    guard=_refuse_changed_source,
                    stage_order=CLIPNOVA_STAGES,
                )
            except (ValueError, OSError) as error:
                # Refused before any write: a future-version, wrong-lane or changed-source state is left as it is.
                print(f"      [ERROR] {error}")
                return self._empty_result(layout, started, reason=str(error))
            if resuming:
                print(f"      Resuming run {self.run_id}...")

            # A passing QA report from an earlier attempt is only reusable if the QA stage is intact now.
            # Keep its exact bytes, then remove the file so no stale verdict survives this attempt.
            qa_raw = None
            try:
                if state.has_stage("qa") and state.stage_is_intact("qa"):
                    qa_raw = qa_path.read_bytes()
            except OSError:
                qa_raw = None
            try:
                qa_path.unlink(missing_ok=True)
            except OSError as error:
                reason = f"Cannot remove prior QA report: {error}"
                try:
                    invalidation = QaReport(self.run_id, "clipnova", [
                        GateResult("qa_invalidated", Status.ERROR, reason, {}, True)
                    ], datetime.utcnow().isoformat())
                    invalidation.write(qa_path)
                except Exception as overwrite_error:
                    reason += f"; cannot write blocking invalidation report: {overwrite_error}"
                _record_stage_failure(state, "qa", reason)
                return self._empty_result(layout, started, reason=reason)

            clipnova_root = self.content_root / "ClipNova"
            clipnova_root.mkdir(parents=True, exist_ok=True)
            incoming_dir = clipnova_root / "Incoming"
            working_dir = clipnova_root / "Working"
            incoming_dir.mkdir(parents=True, exist_ok=True)
            working_dir.mkdir(parents=True, exist_ok=True)
            staged_dir = run_paths["assets"] / "staged"  # the run's own copies of the clips it uses

            def run_stage(name, work):
                """Run one stage through the shared executor; a validated checkpoint is reused instead."""
                ran: list[str] = []

                def tracked():
                    ran.append(name)
                    return work()

                artifacts = list(execute_stage(state, name, tracked))
                if not ran:
                    print(f"      Reusing completed '{name}' stage")
                return artifacts

            print(f"[1/7] Fetching clip sources...")
            try:
                def fetch_work():
                    if clip_list_path is not None:
                        sources = load_clip_list(clip_list_path, allow_local_paths=True)
                    else:
                        exclude = load_used_clip_keys(self.content_root)
                        sources = fetch_trending_sources(
                            max_clips=int(getattr(self.config, "clipnova_max_clips", 1)),
                            max_source_minutes=int(getattr(self.config, "clipnova_max_source_minutes", 30)),
                            region=str(getattr(self.config, "clipnova_region", "US")),
                            exclude_keys=exclude,
                        )
                    print(f"      Discovered {len(sources)} clip(s)")
                    snapshot = run_paths["scripts"] / SOURCES_FILENAME
                    atomic_write_json(snapshot, {"sources": [_source_record(s) for s in sources]})
                    return [snapshot]

                fetch_paths = run_stage("fetch", fetch_work)
            except (FetchError, ClipListError) as error:
                print(f"      [ERROR] {error}")
                return self._empty_result(layout, started)
            sources = _load_sources(fetch_paths[0])

            print(f"[2/7] Ingesting clips...")
            try:
                def ingest_work():
                    resolved, download_issues = self._resolve_downloads(sources, incoming_dir)
                    for issue in download_issues:
                        print(f"      [WARN] Download failed: {issue['message']}")
                    provider = LocalClipProvider(resolved)
                    report = run_ingestion(provider, working_dir)
                    report = report.__class__(
                        accepted=report.accepted,
                        rejected=report.rejected + tuple(download_issues),
                        skipped=report.skipped,
                    )
                    write_report(report, run_paths["scripts"] / "ingestion_report.json")
                    print(f"      Accepted: {len(report.accepted)}  Reused: {len(report.skipped)}  Rejected: {len(report.rejected)}")
                    staged_clips = list(report.accepted) + list(report.skipped)
                    if not staged_clips:
                        raise RuntimeError("No usable clips were staged.")
                    owned = [_own_copy(item, staged_dir) for item in staged_clips]
                    _remember_source_hashes(state, staged_clips)
                    ingested = run_paths["scripts"] / INGESTED_FILENAME
                    atomic_write_json(ingested, {"clips": [_staged_record(item, run_paths["assets"]) for item in owned]})
                    return [ingested, *(item.path for item in owned)]

                ingest_paths = run_stage("ingest", ingest_work)
            except Exception as error:
                print(f"      [ERROR] {error}")
                return self._empty_result(layout, started)
            usable = _load_staged(ingest_paths[0], run_paths["assets"])

            print(f"[3/7] Detecting highlights...")
            try:
                def highlights_work():
                    saved = []
                    for staged in usable:
                        source = staged.clip
                        highlights = detect_highlights_from_audio(
                            staged.path,
                            source.clip_id,
                            min_duration=float(_cfg(self.config, "clipnova_min_highlight_duration", 15.0)),
                            max_duration=float(_cfg(self.config, "clipnova_max_highlight_duration", 30.0)),
                            max_highlights=int(_cfg(self.config, "clipnova_max_highlights", 1)),
                        )
                        if not highlights:
                            highlights = [HighlightWindow(clip_id=source.clip_id, start=0.0, end=0.0, energy_score=0.0)]
                        target = run_paths["scripts"] / f"{source.clip_id}_highlights.json"
                        save_highlight_windows(highlights, target)
                        saved.append(target)
                    return saved

                highlight_paths = run_stage("highlights", highlights_work)
            except Exception as error:
                print(f"      [ERROR] {error}")
                return self._empty_result(layout, started)
            highlight_windows = {
                staged.clip.clip_id: load_highlight_windows(path) for staged, path in zip(usable, highlight_paths)
            }
            total_highlights = sum(len(windows) for windows in highlight_windows.values())

            print(f"[4/7] Generating commentary + voiceover...")
            try:
                def commentary_work():
                    if not bool(_cfg(self.config, "clipnova_enable_commentary", True)):
                        return []
                    produced = []
                    for staged in usable:
                        source = staged.clip
                        for index, highlight in enumerate(highlight_windows[source.clip_id]):
                            commentary = generate_commentary_script(
                                source,
                                highlight,
                                energy_threshold=float(_cfg(self.config, "clipnova_highlight_energy_threshold", 1.5)),
                                provider=str(_cfg(self.config, "clipnova_commentary_provider", "openrouter")),
                            )
                            commentary_path = run_paths["scripts"] / f"{source.clip_id}_{index + 1:02d}_commentary.json"
                            save_commentary(commentary, commentary_path)
                            voiceover_path = run_paths["scripts"] / f"{source.clip_id}_{index + 1:02d}_voiceover.mp3"
                            print(f"      {source.clip_id}: synthesizing voiceover...")
                            seconds = synthesize_voiceover(
                                commentary.text,
                                voiceover_path,
                                voice=str(_cfg(self.config, "clipnova_commentary_voice", "en-US-ChristopherNeural")),
                            )
                            _narration_sidecar(voiceover_path).write_text(
                                json.dumps({"seconds": float(seconds or 0.0)}), encoding="utf-8")
                            produced.append(commentary_path)
                            if voiceover_path.is_file():
                                produced.append(voiceover_path)
                    return produced

                commentary_paths = run_stage("commentary", commentary_work)
            except Exception as error:
                print(f"      [ERROR] {error}")
                return self._empty_result(layout, started)
            total_commentary = sum(1 for path in commentary_paths if path.name.endswith("_commentary.json"))

            print(f"[5/7] Rendering vertical clips...")
            required_paths = [run_dir / f"{staged.clip.clip_id}_{index + 1:02d}.mp4"
                              for staged in usable
                              for index, _ in enumerate(highlight_windows[staged.clip.clip_id])]
            rendered_now: list[Path] = []
            failure_reason = None
            try:
                def render_work():
                    rendered_now.clear()
                    for staged in usable:
                        source = staged.clip
                        for index, highlight in enumerate(highlight_windows[source.clip_id]):
                            print(f"      {source.clip_id}: rendering...")
                            voiceover_path = run_paths["scripts"] / f"{source.clip_id}_{index + 1:02d}_voiceover.mp3"
                            if not voiceover_path.exists():
                                voiceover_path = None
                            out_path = run_dir / f"{source.clip_id}_{index + 1:02d}.mp4"
                            hook_text = source.title or f"{source.clip_id} - viral moment"
                            final = create_viral_gaming_clip(
                                staged.path,
                                out_path,
                                source.clip_id,
                                highlight=highlight,
                                hook_text=hook_text,
                                voiceover_path=voiceover_path,
                                game_audio_volume=float(_cfg(self.config, "clipnova_game_audio_volume", 0.25)),
                                voice_volume=float(_cfg(self.config, "clipnova_commentary_volume", 1.0)),
                                max_duration=float(_cfg(self.config, "clipnova_max_clip_seconds", 30.0)),
                                target_resolution=tuple(_cfg(self.config, "target_resolution", (1080, 1920))),
                            )
                            if final == staged.path:
                                raise RuntimeError(f"Render failed for {out_path.name}")
                            if Path(final) != out_path or not out_path.is_file():
                                raise RuntimeError(f"Render incomplete for {out_path.name}")
                            rendered_now.append(out_path)
                            record_used_clip(self.content_root, source)
                    return list(rendered_now)

                rendered = len(run_stage("render", render_work))
            except Exception as error:
                rendered = len(rendered_now)
                failure_reason = f"render: {error}"
                print(f"      [ERROR] {error}")

            print(f"[6/7] Packaging output...")
            meta_generator = ViralMetadataGenerator()
            try:
                def package_work():
                    artifacts: list[Path] = []
                    wrote_post_metadata = False
                    for staged in usable:
                        source = staged.clip
                        for index, highlight in enumerate(highlight_windows[source.clip_id]):
                            out_path = run_dir / f"{source.clip_id}_{index + 1:02d}.mp4"
                            if not out_path.exists():
                                continue
                            metadata: ClipMetadata = meta_generator.generate_metadata(
                                clip_id=out_path.stem,
                                clip_source=source,
                                highlights=[highlight],
                            )
                            metadata_json = run_paths["scripts"] / f"{out_path.stem}_metadata.json"
                            save_metadata(metadata, metadata_json)
                            metadata_txt = run_dir / f"{out_path.stem}_metadata.txt"
                            save_metadata_text(metadata, metadata_txt)
                            report_json = run_paths["scripts"] / f"{out_path.stem}_report.json"
                            write_clip_report(report_json, source=source, clip_path=out_path, highlight=highlight, metadata=metadata)
                            thumbnail = run_dir / f"{out_path.stem}_thumbnail.jpg"
                            variants = []
                            if extract_clip_thumbnail(out_path, thumbnail):
                                variants = generate_thumbnail_variants(thumbnail, run_dir, out_path.stem)
                            _write_post_metadata(run_dir, metadata, out_path, thumbnail)
                            wrote_post_metadata = True
                            artifacts += [metadata_json, metadata_txt, report_json, *variants]
                            if thumbnail.is_file():
                                artifacts.append(thumbnail)
                    if wrote_post_metadata:
                        artifacts.append(run_dir / "post_metadata.json")
                    return artifacts

                run_stage("package", package_work)
            except Exception as error:
                failure_reason = failure_reason or f"package: {error}"
                print(f"      [ERROR] {error}")

            print(f"[7/7] Validating output...")
            # A verified QA stage is restored from the bytes kept above; the stage check then reuses it.
            if failure_reason is None and qa_raw is not None and state.can_resume_stage("package"):
                qa_path.write_bytes(qa_raw)

            def qa_work():
                results = []
                for path in required_paths:
                    clip_id, ordinal = path.stem.rsplit("_", 1)
                    index = int(ordinal) - 1
                    highlight = highlight_windows[clip_id][index]
                    voiceover_path = run_paths["scripts"] / f"{path.stem}_voiceover.mp3"
                    if not voiceover_path.is_file():
                        # Optional commentary skipped: no narration exists for this clip, so nothing needs to fit.
                        narration_result = GateResult("narration_fits_edit", Status.PASS, "No narration for this clip", {}, False)
                    else:
                        try:
                            narration_ms = _recorded_narration_seconds(voiceover_path) * 1000.0
                            edit_ms = highlight.duration * 1000.0
                            narration_result = narration_fits_edit(GateContext(
                                self.run_id, "clipnova", run_dir, path,
                                {"narration_duration_ms": narration_ms, "edit_duration_ms": edit_ms,
                                 "timeline_duration_ms": edit_ms, "tolerance_ms": 50},
                            ))
                        except Exception as error:
                            narration_result = GateResult(
                                "narration_fits_edit", Status.ERROR,
                                f"Could not measure narration duration: {error}", {}, True,
                            )
                    def checked_gate(ctx):
                        before = _sha256(path)
                        result = clipnova_gate(ctx)
                        after = _sha256(path)
                        if before != after:
                            raise RuntimeError(f"Video changed during QA: {path}")
                        # Cover and metadata are part of the package: validated and recorded here, before finalize.
                        deliverables = clipnova_deliverables(path)
                        return GateResult(result.gate_id, result.status, result.message,
                                          {**result.evidence, "path": str(path), "sha256": after,
                                           "deliverables": deliverables}, result.blocks_publish)
                    context = GateContext(self.run_id, "clipnova", run_dir, path, {
                        "validator": validate_clipnova_output,
                        "max_duration": float(_cfg(self.config, "clipnova_max_clip_seconds", 30.0)),
                        "target_resolution": tuple(_cfg(self.config, "target_resolution", (1080, 1920))),
                    })
                    gate_result = run_gates([("clipnova", checked_gate)], context).results[0]
                    if gate_result.status == Status.ERROR:
                        try:
                            digest = _sha256(path)
                        except OSError:
                            digest = None
                        gate_result = GateResult(gate_result.gate_id, gate_result.status, gate_result.message,
                                                 {**gate_result.evidence, "path": str(path), "sha256": digest}, True)
                    if narration_result.status != Status.PASS:
                        # One QA result per output: a narration failure blocks this clip's result.
                        gate_result = GateResult(
                            gate_result.gate_id,
                            narration_result.status if narration_result.status == Status.ERROR else Status.FAIL,
                            f"{gate_result.message}; {narration_result.message}",
                            {**gate_result.evidence, "narration_fits_edit": narration_result.evidence},
                            True,
                        )
                    results.append(gate_result)
                if failure_reason or not required_paths or rendered != len(required_paths):
                    results.append(GateResult("render", Status.FAIL, failure_reason or "Incomplete render", {}, True))
                report = QaReport(self.run_id, "clipnova", results, datetime.utcnow().isoformat())
                finalize_qa_report(report, run_dir)
                if not results or any(r.status != Status.PASS for r in results):
                    raise _QaFailed("; ".join(r.message for r in results if r.status != Status.PASS) or "QA produced no results")
                return [qa_path]

            try:
                run_stage("qa", qa_work)
                qa_record = {"passed": True, "reason": "All validations passed"}
            except _QaFailed as error:
                qa_record = {"passed": False, "reason": str(error)}
            except Exception as error:
                qa_path.unlink(missing_ok=True)
                qa_record = {"passed": False, "reason": f"QA error: {error}"}
                print(f"      [ERROR] QA failed: {error}")

            export_paths: list[str] = []
            if qa_record.get("passed"):
                try:
                    report = QaReport.load(qa_path)
                    if len(report.results) != len(required_paths):
                        raise ValueError("QA evidence does not match required outputs")
                    qa_attempt = state.attempt_of("qa")
                    for path, result in zip(required_paths, report.results):
                        if result.status != Status.PASS or result.evidence.get("path") != str(path):
                            raise ValueError(f"Missing passing QA evidence for {path}")
                        names = _export_folder_names(self.run_id, path.stem, qa_attempt)
                        exported = _export_output(path, result.evidence.get("deliverables"), names)
                        _record_export(state, path.stem, exported.name)
                        export_paths.append(str(exported))
                except Exception as error:
                    qa_record = {"passed": False, "reason": f"Export failed: {error}"}
                    print(f"      [ERROR] {qa_record['reason']}")
                    # The verdict is no longer backed by a delivered export: the next resume re-verifies QA and exports again.
                    _record_stage_failure(state, "qa", qa_record["reason"])
            if qa_record.get("passed"):
                # Terminal status is complete only once every stage and every export has been verified.
                try:
                    state.mark_complete()
                except RunStateError as error:
                    qa_record = {"passed": False, "reason": f"Run state is not complete: {error}"}
                    print(f"      [ERROR] {qa_record['reason']}")

            total_time = time.time() - started
            print()
            print("+" + "-" * 50 + "+")
            print(f"  {'Complete' if qa_record.get('passed') else 'Failed'} in {total_time:.1f}s  |  {rendered} clip(s) rendered")
            print("  Output: " + str(run_dir))
            print("+" + "-" * 50 + "+")
            print()

            return ClipNovaRunResult(
                run_id=self.run_id,
                manifest_path=run_dir / MANIFEST_FILENAME,
                ingested=len(usable),
                downloaded=sum(1 for s in sources if s.needs_download),
                highlights=total_highlights,
                commentary=total_commentary,
                rendered=rendered,
                reports_dir=run_paths["scripts"],
                final_videos_dir=run_dir,
                total_processing_time=total_time,
                passed_qa=bool(qa_record.get("passed")),
                status="complete" if qa_record.get("passed") else "failed",
                reason=qa_record.get("reason", ""),
            )

    def _empty_result(self, layout, started, reason="") -> ClipNovaRunResult:
        run_paths = layout.ensure_run(self.run_id)
        return ClipNovaRunResult(
            run_id=self.run_id,
            manifest_path=run_paths["final"] / MANIFEST_FILENAME,
            ingested=0,
            downloaded=0,
            highlights=0,
            commentary=0,
            rendered=0,
            reports_dir=run_paths["scripts"],
            final_videos_dir=run_paths["final"],
            total_processing_time=time.time() - started,
            reason=reason,
        )



def write_clip_report(
    path: Path,
    source: ClipSource,
    clip_path: Path,
    highlight: HighlightWindow,
    metadata: ClipMetadata,
) -> None:
    """Write a per-clip JSON report for downstream tooling."""
    from pipeline.artifacts import atomic_write_json

    payload = {
        "clip_id": source.clip_id,
        "source_url": source.download_url or str(source.local_path or ""),
        "game": source.game,
        "title": source.title,
        "clip_file": clip_path.name,
        "highlight": {
            "start": highlight.start,
            "end": highlight.end,
            "duration": highlight.duration,
            "energy_score": highlight.energy_score,
        },
        "metadata": {
            "title": metadata.title,
            "description": metadata.description,
            "tags": list(metadata.tags),
            "hook_text": metadata.hook_text,
            "estimated_engagement_score": metadata.estimated_engagement_score,
        },
    }
    atomic_write_json(path, payload)


def _write_post_metadata(run_dir: Path, metadata: ClipMetadata, out_path: Path, thumbnail: Path) -> None:
    from pipeline.artifacts import atomic_write_json

    atomic_write_json(
        run_dir / "post_metadata.json",
        {
            "title": metadata.title,
            "description": metadata.description,
            "tags": list(metadata.tags),
            "category": metadata.category,
            "video_file": out_path.name,
            "thumbnail_file": thumbnail.name if thumbnail.exists() else None,
            "hook_text": metadata.hook_text,
        },
    )


def run_clipnova_complete(
    clip_list_path: Path | None = None,
    content_root: str | Path | None = None,
    resume_run_id: str | None = None,
) -> ClipNovaRunResult:
    return ClipNovaRunner(
        content_root=content_root,
        run_id=resume_run_id,
    ).run(Path(clip_list_path) if clip_list_path is not None else None)
