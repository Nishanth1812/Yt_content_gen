"""Core runner for the clips pipeline.

Orchestrates per-source acquisition, transcription, selection, rendering,
QA and promotion of finished three-file packages to the ClipNova export root.
The pipeline stages (``acquire``, ``transcribe``, ``select``, ``render``,
``qa``, ``export``) run in one channel lock; per-candidate records persist the
source ID, exact millisecond interval and staging paths before promotion.

Sources, transcription and selection come from sibling modules
(``pipeline.clips.sources``, ``pipeline.clips.selection``,
``pipeline.clips.render``) and are imported lazily, so this runner loads
before the parallel slices land. This module owns run state, locking,
promotion, deduplication and the ``RunSummary`` contract.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from filelock import FileLock, Timeout as FileLockTimeout

from core.config import PipelineConfig
from pipeline.artifacts import ContentLayout, RunManifest, atomic_write_json, file_hash
from pipeline.sideplot_upload import next_video_number

__all__ = ["CLIPS_STAGES", "EXPORT_FILES", "RunOptions", "RunSummary", "run_clips"]

#: Aggregate stages recorded in working state and the run manifest.
CLIPS_STAGES = ("intake", "acquire", "transcribe", "select", "render", "qa", "export")
#: Files every finalized clip folder must contain.
EXPORT_FILES = ("master.mp4", "cover.jpg", "metadata.txt")
CHANNEL_LOCK_TIMEOUT_SECONDS = 900.0
DEDUP_OVERLAP = 0.7
DEFAULT_MAX_CLIPS_PER_SOURCE = 3
MIN_MAX_CLIPS_PER_SOURCE = 1
MAX_MAX_CLIPS_PER_SOURCE = 10


@dataclass(frozen=True)
class RunOptions:
    """Public input to :func:`run_clips`."""

    sources: tuple[Any, ...] = ()
    intake_errors: tuple[str, ...] = ()
    max_clips_per_source: int = DEFAULT_MAX_CLIPS_PER_SOURCE
    credit_line: str = ""
    output_root: Path | None = None
    resume_run_id: str | None = None


@dataclass(frozen=True)
class RunSummary:
    """Outcome of one run; paths point into the export root or the run state."""

    run_id: str
    report_path: Path
    exported: tuple[Path, ...] = ()
    reused: tuple[Path, ...] = ()
    failures: tuple[str, ...] = ()
    no_qualifying: tuple[str, ...] = ()


# --------------------------------------------------------------------------- #
# Lazy stage imports (sibling modules may not exist yet)
# --------------------------------------------------------------------------- #


def _import_sources():
    from pipeline.clips import sources
    return sources


def _import_selection():
    from pipeline.clips import selection
    return selection


def _import_render():
    from pipeline.clips import render
    return render


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _roots(options: RunOptions) -> tuple[Path, Path]:
    """Return (working_root, export_root) for a run.

    Defaults are ``Path(PipelineConfig.content_root)/"Clips"/"Working"`` and
    ``Path(PipelineConfig.clipnova_final_videos_dir)``; an explicit
    ``--output-root`` isolates both under ``root/Working`` and ``root/Videos``.
    """
    if options.output_root is not None:
        root = Path(options.output_root).expanduser()
        return root / "Working", root / "Videos"
    return (
        Path(PipelineConfig.content_root) / "Clips" / "Working",
        Path(PipelineConfig.clipnova_final_videos_dir).expanduser(),
    )


def _new_run_id() -> str:
    return f"clips-{datetime.now():%Y%m%d-%H%M%S-%f}"


def _persist(state_path: Path, manifest: RunManifest) -> None:
    manifest.data["updated_at"] = datetime.now().isoformat(timespec="seconds")
    atomic_write_json(state_path, manifest.data)


def _source_record(source: Any) -> dict[str, Any]:
    if isinstance(source, Mapping):
        return dict(source)
    record: dict[str, Any] = {}
    for key in ("video_id", "url", "kind", "local_path", "creator", "title"):
        value = getattr(source, key, None)
        if value is not None:
            record[key] = str(value)
    record.setdefault("video_id", "")
    return record


def _new_state(run_id: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    stamp = datetime.now().isoformat(timespec="seconds")
    return {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": stamp,
        "updated_at": stamp,
        "inputs": dict(inputs),
        "sources": {},
        "candidates": [],
        "stages": {
            name: {"status": "pending", "error": None} for name in CLIPS_STAGES
        },
    }


def _intact(folder: Path) -> bool:
    """True when the folder holds the three export files, all non-empty."""
    try:
        return all(
            (folder / name).is_file() and (folder / name).stat().st_size > 0
            for name in EXPORT_FILES
        )
    except OSError:
        return False


def _overlap_fraction(a_start: int, a_end: int, b_start: int, b_end: int) -> float:
    lo = max(a_start, b_start)
    hi = min(a_end, b_end)
    if hi <= lo:
        return 0.0
    shorter = min(a_end - a_start, b_end - b_start)
    return (hi - lo) / shorter if shorter > 0 else 0.0


def _overlaps_accepted(window: Any, accepted: Sequence[tuple[int, int]]) -> bool:
    start = int(getattr(window, "start_ms", 0) or 0)
    end = int(getattr(window, "end_ms", 0) or 0)
    return any(
        _overlap_fraction(start, end, other_start, other_end) >= DEDUP_OVERLAP
        for other_start, other_end in accepted
    )


def _duplicate_folder(
    video_id: str, start_ms: int, end_ms: int, existing: Sequence[Mapping[str, Any]]
) -> Path | None:
    """The intact folder that already covers this clip, if any."""
    for entry in existing:
        if entry.get("video_id") != video_id:
            continue
        folder = entry.get("folder")
        other_start = entry.get("start_ms")
        other_end = entry.get("end_ms")
        if other_start is not None and other_end is not None:
            if _overlap_fraction(
                start_ms, end_ms, int(other_start), int(other_end)
            ) >= DEDUP_OVERLAP:
                return Path(folder) if folder else None
        elif folder:
            return Path(folder)
    return None


def _existing_clips(working_root: Path, videos_root: Path) -> list[dict[str, Any]]:
    """Intact final exports known globally.

    Walks every run's candidate records so a repeated clip is deduped by
    source ID and interval even across runs. Folders without records (for
    example from another tool) are consulted by presence only.
    """
    existing: list[dict[str, Any]] = []
    seen: set[str] = set()
    runs_dir = working_root / "runs"
    if runs_dir.is_dir():
        for run_dir in sorted(runs_dir.iterdir()):
            for record in _load_candidate_records(run_dir):
                if record.get("status") not in ("staged", "promoted"):
                    continue
                folder = Path(str(record.get("folder") or ""))
                if folder.parent.resolve() != videos_root.resolve() or folder.name in seen or not _intact(folder):
                    continue
                seen.add(folder.name)
                existing.append({
                    "video_id": record.get("video_id"),
                    "start_ms": record.get("start_ms"),
                    "end_ms": record.get("end_ms"),
                    "folder": folder,
                })
    if videos_root.is_dir():
        for folder in sorted(videos_root.iterdir()):
            if not folder.is_dir() or folder.name in seen or not _intact(folder):
                continue
            seen.add(folder.name)
            existing.append(
                {"video_id": None, "start_ms": None, "end_ms": None, "folder": folder}
            )
    return existing


def _load_candidate_records(run_dir: Path) -> list[dict[str, Any]]:
    records_dir = run_dir / "candidates"
    if not records_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for path in sorted(records_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("video_id"):
            records.append(data)
    return records


def _write_candidate_record(record_path: Path, record: Mapping[str, Any]) -> None:
    record_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(record_path, dict(record))


def _copy_file(source: Path, destination: Path) -> None:
    with source.open("rb") as reader, destination.open("wb") as writer:
        shutil.copyfileobj(reader, writer, length=1024 * 1024)
        writer.flush()
        os.fsync(writer.fileno())
    if destination.stat().st_size == 0:
        raise OSError(f"empty export file: {destination.name}")


def _promote_export(
    videos_root: Path,
    run_dir: Path,
    media: Any,
    window: Any,
    rendered: Any,
    metadata_text: str,
) -> tuple[Path, bool] | None:
    """Stage the three files beside the destination and promote by rename.

    Returns ``(folder, promoted)`` or ``None`` when the export is not
    promotable (interrupted or incomplete). A folder that already exists
    intact is returned with ``promoted=False`` so the caller reports it as
    reused instead of overwriting it.
    """
    name = f"Video_{next_video_number(videos_root)}"
    target = videos_root / name
    staging = Path(tempfile.mkdtemp(prefix=f".{name}.", suffix=".stage", dir=videos_root))
    record_path = run_dir / "candidates" / f"{name}.json"
    record: dict[str, Any] = {}
    try:
        for source, dest_name in ((rendered.master, "master.mp4"), (rendered.cover, "cover.jpg")):
            _copy_file(Path(source), staging / dest_name)
        metadata_path = run_dir / "export" / f"{name}_metadata.txt"
        metadata_path.parent.mkdir(parents=True, exist_ok=True)
        metadata_path.write_text(metadata_text, encoding="utf-8")
        _copy_file(metadata_path, staging / "metadata.txt")
        # Persist the reservation before promoting so a crash after the rename
        # reconciles through the record plus the intact-folder check.
        record = {
            "schema_version": 1,
            "video_id": getattr(window, "video_id", ""),
            "start_ms": int(getattr(window, "start_ms", 0) or 0),
            "end_ms": int(getattr(window, "end_ms", 0) or 0),
            "folder": str(target),
            "staging": str(staging),
            "files": list(EXPORT_FILES),
            "passed": True,
            "master_sha256": file_hash(staging / "master.mp4"),
            "status": "staged",
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        _write_candidate_record(record_path, record)
        if target.exists():
            return None
        os.replace(staging, target)
    except OSError:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    record["status"] = "promoted"
    record["staging"] = str(target)
    _write_candidate_record(record_path, record)
    return target, True


def _reject_resume_edits(options: RunOptions) -> None:
    rejected = []
    if options.sources:
        rejected.append("sources")
    if options.intake_errors:
        rejected.append("intake errors")
    if options.credit_line:
        rejected.append("credit line")
    if options.max_clips_per_source != DEFAULT_MAX_CLIPS_PER_SOURCE:
        rejected.append("max_clips_per_source")
    if rejected:
        raise ValueError(
            "--resume reuses the saved source and editorial options; "
            "rejected: " + ", ".join(rejected)
        )


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #


def run_clips(options: RunOptions) -> RunSummary:
    """Run the clips pipeline for ``options.sources`` and summarize the outcome."""
    max_clips = options.max_clips_per_source
    if not MIN_MAX_CLIPS_PER_SOURCE <= max_clips <= MAX_MAX_CLIPS_PER_SOURCE:
        raise ValueError(
            f"max_clips_per_source must be between {MIN_MAX_CLIPS_PER_SOURCE} "
            f"and {MAX_MAX_CLIPS_PER_SOURCE}"
        )
    working_root, videos_root = _roots(options)
    videos_root.mkdir(parents=True, exist_ok=True)
    working_root.mkdir(parents=True, exist_ok=True)
    # The channel lock belongs to the work tree, never the delivery folder: a
    # native POSIX lock keeps its pathname after release, so a lock in the
    # export root would leave a stray file beside the finished Video_N folders.
    lock_path = working_root / "clips.lock"
    try:
        with FileLock(str(lock_path), timeout=CHANNEL_LOCK_TIMEOUT_SECONDS):
            return _run_locked(options, working_root, videos_root)
    except FileLockTimeout as error:
        raise RuntimeError("another clips run is active on this channel") from error


def _run_locked(
    options: RunOptions, working_root: Path, videos_root: Path
) -> RunSummary:
    run_id = options.resume_run_id or _new_run_id()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise ValueError("invalid clips run ID")
    run_dir = working_root / "runs" / run_id
    state_path = run_dir / "state.json"
    if options.resume_run_id:
        if not state_path.is_file():
            raise ValueError(f"no saved clips run {options.resume_run_id!r}")
        _reject_resume_edits(options)
        data = json.loads(state_path.read_text(encoding="utf-8"))
        manifest = RunManifest(data["run_id"], ContentLayout(run_dir), data)
        from pipeline.clips.sources import SourceRequest

        saved = data.get("inputs", {})
        requests = []
        for item in saved.get("sources", ()):
            request = dict(item)
            if request.get("local_path") is not None:
                request["local_path"] = Path(request["local_path"])
            requests.append(SourceRequest(**request))
        options = replace(
            options,
            sources=tuple(requests),
            intake_errors=tuple(saved.get("intake_errors", ())),
            max_clips_per_source=saved.get("max_clips_per_source", DEFAULT_MAX_CLIPS_PER_SOURCE),
            credit_line=saved.get("credit_line", ""),
        )
    else:
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest = RunManifest(
            run_id,
            ContentLayout(run_dir),
            _new_state(run_id, {
                "sources": [_source_record(source) for source in options.sources],
                "intake_errors": list(options.intake_errors),
                "max_clips_per_source": options.max_clips_per_source,
                "credit_line": options.credit_line,
                "output_root": (
                    str(options.output_root) if options.output_root is not None else None
                ),
            }),
        )
        _persist(state_path, manifest)

    state_sources = manifest.data.setdefault("sources", {})
    exported: list[Path] = []
    reused: list[Path] = []
    failures: list[str] = list(options.intake_errors)
    no_qualifying: list[str] = []
    sources_mod = _import_sources()
    selection_mod = _import_selection()
    render_mod = _import_render()

    # Reconcile interrupted promotions: a crash between the rename and the
    # terminal record must not overwrite the folder, and a later run reuses
    # it through the persisted reservation and the intact-file check.
    manifest.start_stage("intake")
    records = _load_candidate_records(run_dir)
    for record in records:
        folder = Path(str(record.get("folder") or ""))
        if not folder or not folder.is_dir():
            continue
        if record.get("status") not in ("staged", "promoted"):
            continue
        if _intact(folder):
            if folder not in reused:
                reused.append(folder)
        else:
            failures.append(
                f"{record.get('video_id', folder.name)}: {folder.name}: "
                "interrupted export is incomplete; folder left untouched"
            )
    manifest.finish_stage("intake", artifact={"candidate_records": [str(r.get("folder")) for r in records]})
    _persist(state_path, manifest)

    existing = _existing_clips(working_root, videos_root)

    for source in options.sources:
        video_id = str(getattr(source, "video_id", "") or "?")
        previous = state_sources.get(video_id, {})
        if options.resume_run_id:
            if previous.get("status") == "no_qualifying" and not previous.get("failures"):
                no_qualifying.append(video_id)
                continue
            previous_folders = tuple(Path(folder) for folder in previous.get("folders", ()))
            if previous.get("status") == "exported" and previous_folders and all(
                _intact(folder) for folder in previous_folders
            ):
                reused.extend(folder for folder in previous_folders if folder not in reused)
                continue
        stage = "acquire"
        source_failures: list[str] = []
        source_folders: list[str] = []
        source_warnings: list[str] = []
        windows: tuple[Any, ...] = ()
        try:
            manifest.start_stage("acquire")
            print(f"[{video_id}] Acquiring source", file=sys.stderr, flush=True)
            media = sources_mod.acquire_source(source, run_dir / "acquire")
            manifest.finish_stage("acquire", artifact={
                "video_id": getattr(media, "video_id", video_id),
                "path": str(getattr(media, "path", "")),
                "sha256": getattr(media, "sha256", None),
                "duration_seconds": getattr(media, "duration_seconds", None),
                "has_audio": getattr(media, "has_audio", None),
            })
            _persist(state_path, manifest)

            stage = "transcribe"
            print(f"[{video_id}] Transcribing audio", file=sys.stderr, flush=True)
            manifest.start_stage("transcribe")
            transcript = None
            try:
                transcript = selection_mod.transcribe_source(media, run_dir / "transcribe")
            except Exception as error:
                # ASR is retryable and distinct from a completed empty transcript;
                # visual candidates stay usable for review.
                source_failures.append(
                    f"transcribe failed (retryable, visual candidates retained): {error}"
                )
                transcript = None
            manifest.finish_stage("transcribe", artifact={"transcript": transcript is not None})
            _persist(state_path, manifest)

            stage = "select"
            print(f"[{video_id}] Selecting highlights", file=sys.stderr, flush=True)
            manifest.start_stage("select")
            result = selection_mod.select_clips(
                media, transcript, options.max_clips_per_source, run_dir / "select"
            )
            windows = tuple(getattr(result, "windows", ()) or ())
            for message in getattr(result, "errors", ()) or ():
                source_failures.append(str(message))
            manifest.finish_stage("select", artifact={"windows": len(windows)})
            _persist(state_path, manifest)

            stage = "render"
            manifest.start_stage("render")
            accepted: list[tuple[int, int]] = []
            exported_here: list[Path] = []
            for window in windows:
                start_ms = int(getattr(window, "start_ms", 0) or 0)
                end_ms = int(getattr(window, "end_ms", 0) or 0)
                label = f"{video_id} {getattr(window, 'mode', '')} {start_ms}-{end_ms}"
                if _overlaps_accepted(window, accepted):
                    continue
                duplicate = _duplicate_folder(video_id, start_ms, end_ms, existing)
                if duplicate is not None:
                    if duplicate not in reused:
                        reused.append(duplicate)
                    continue
                manifest.start_stage("qa")
                rendered = render_mod.render_clip(media, transcript, window, run_dir / "render")
                qa = render_mod.validate_clip(rendered, window)
                qa_errors = tuple(getattr(qa, "errors", ()) or ())
                if qa_errors:
                    source_failures.append(f"{label}: QA failed: {'; '.join(qa_errors)}")
                    manifest.fail_stage("qa", "; ".join(qa_errors))
                    _persist(state_path, manifest)
                    continue
                manifest.finish_stage("qa", artifact={"master": str(rendered.master)})
                for warning in getattr(qa, "warnings", ()) or ():
                    source_warnings.append(str(warning))
                if hasattr(rendered, "start_ms") and hasattr(rendered, "end_ms"):
                    window = replace(window, start_ms=rendered.start_ms, end_ms=rendered.end_ms)
                    start_ms, end_ms = window.start_ms, window.end_ms
                metadata_text = render_mod.format_metadata(
                    media, window, options.credit_line, transcript=transcript
                )
                promoted = _promote_export(videos_root, run_dir, media, window, rendered, metadata_text)
                if promoted is None:
                    source_failures.append(
                        f"{label}: export interrupted or incomplete; folder left untouched"
                    )
                    continue
                target, is_new = promoted
                if is_new:
                    exported.append(target)
                    exported_here.append(target)
                    source_folders.append(str(target))
                else:
                    reused.append(target)
                existing.append({
                    "video_id": video_id,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "folder": target,
                })
                accepted.append((start_ms, end_ms))
                _persist(state_path, manifest)
            manifest.finish_stage("render", artifact={"exported": [str(p) for p in exported_here]})
            if not windows and not source_failures:
                no_qualifying.append(video_id)
            state_sources[video_id] = {
                "status": (
                    "failed" if source_failures
                    else "exported" if exported_here
                    else "no_qualifying" if not windows
                    else "completed"
                ),
                "folders": source_folders,
                "failures": source_failures,
                "warnings": source_warnings,
            }
            failures.extend(source_failures)
            _persist(state_path, manifest)
        except Exception as error:
            message = f"{video_id}: {stage} failed: {error}"
            source_failures.append(message)
            state_sources[video_id] = {
                "status": "failed",
                "folders": source_folders,
                "failures": source_failures,
                "warnings": source_warnings,
            }
            failures.append(message)
            manifest.fail_stage(stage, str(error))
            _persist(state_path, manifest)

    report_path = run_dir / "report.json"
    atomic_write_json(report_path, {
        "run_id": run_id,
        "exported": [str(p) for p in exported],
        "reused": [str(p) for p in reused],
        "failures": failures,
        "no_qualifying": no_qualifying,
        "intake_errors": list(options.intake_errors),
        "sources": state_sources,
    })
    manifest.finish_stage("export", artifact={"report": str(report_path)})
    _persist(state_path, manifest)
    return RunSummary(
        run_id=run_id,
        exported=tuple(exported),
        reused=tuple(reused),
        failures=tuple(failures),
        no_qualifying=tuple(no_qualifying),
        report_path=report_path,
    )
