"""ClipNova pipeline orchestration — from manifest URLs to rendered clips.

Generate-only: downloads clip URLs, stages them, detects highlights,
writes AI commentary voiceovers, renders vertical clips, and writes
metadata. It never uploads anything.
"""

import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

from core.config import PipelineConfig

from pipeline.artifacts import ContentLayout, RunManifest, atomic_write_json

from .commentary import CommentaryScript, generate_commentary_script, save_commentary
from .download import DownloadError, download_clip
from .fetch import FetchError, fetch_trending_sources
from .highlights import HighlightWindow, detect_highlights_from_audio, save_highlight_windows
from .metadata import (
    ClipMetadata,
    ViralMetadataGenerator,
    save_metadata,
    save_metadata_text,
)
from .models import ClipSource
from .providers.local import LocalClipProvider
from .qa import validate_clipnova_output
from .render import create_viral_gaming_clip
from .retrieval import run_ingestion, write_report
from .sources import ClipListError, load_clip_list
from .thumbnail import extract_clip_thumbnail, generate_thumbnail_variants
from .used_clips import load_used_clip_keys, record_used_clip
from .voiceover import synthesize_voiceover

CLIPNOVA_STAGES = ("fetch", "ingest", "highlights", "commentary", "render", "package", "qa")


@dataclass(frozen=True)
class ClipNovaRunResult:
    run_id: str
    manifest_path: Path
    ingested: int
    downloaded: int
    highlights: int
    commentary: int = 0
    rendered: int = 0
    final_videos_dir: Path = None  # type: ignore[assignment]
    reports_dir: Path = None  # type: ignore[assignment]
    total_processing_time: float = 0.0
    passed_qa: bool = False

    @property
    def success(self) -> bool:
        return self.rendered > 0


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
        manifest_path = layout.manifest_path(self.run_id)
        if manifest_path.exists():
            manifest = RunManifest.load(manifest_path)
            print(f"      Resuming run {self.run_id}...")
        else:
            manifest = RunManifest.create(
                self.run_id,
                layout,
                {"mode": "clipnova", "clip_list_path": str(clip_list_path) if clip_list_path else None},
                stages=CLIPNOVA_STAGES,
            )
        clipnova_root = self.content_root / "ClipNova"
        clipnova_root.mkdir(parents=True, exist_ok=True)
        incoming_dir = clipnova_root / "Incoming"
        working_dir = clipnova_root / "Working"
        incoming_dir.mkdir(parents=True, exist_ok=True)
        working_dir.mkdir(parents=True, exist_ok=True)

        def begin(stage):
            manifest.start_stage(stage)

        def finish(stage, artifact=None):
            manifest.finish_stage(stage, artifact)
            manifest.write()

        def fail(stage, error):
            manifest.fail_stage(stage, str(error))
            manifest.write()

        print(f"[1/7] Fetching clip sources...")
        try:
            begin("fetch")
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
            finish("fetch", {"count": len(sources)})
        except (FetchError, ClipListError) as error:
            fail("fetch", error)
            print(f"      [ERROR] {error}")
            return self._empty_result(layout, manifest, started)

        print(f"[2/7] Ingesting clips...")
        try:
            begin("ingest")
            sources, download_issues = self._resolve_downloads(sources, incoming_dir)
            for issue in download_issues:
                print(f"      [WARN] Download failed: {issue['message']}")
            provider = LocalClipProvider(sources)
            report = run_ingestion(provider, working_dir)
            report = report.__class__(
                accepted=report.accepted,
                rejected=report.rejected + tuple(download_issues),
                skipped=report.skipped,
            )
            write_report(report, run_paths["scripts"] / "ingestion_report.json")
            print(f"      Accepted: {len(report.accepted)}  Reused: {len(report.skipped)}  Rejected: {len(report.rejected)}")
            finish("ingest", {"accepted": len(report.accepted), "skipped": len(report.skipped)})
        except Exception as error:
            fail("ingest", error)
            print(f"      [ERROR] {error}")
            return self._empty_result(layout, manifest, started)

        usable = report.accepted + report.skipped
        if not usable:
            print("      [ERROR] No usable clips were staged.")
            return self._empty_result(layout, manifest, started)

        total_highlights = 0
        total_commentary = 0
        rendered = 0
        meta_generator = ViralMetadataGenerator()
        highlight_windows: dict[str, list[HighlightWindow]] = {}

        print(f"[3/7] Detecting highlights...")

        def _try_resume_highlights() -> dict | None:
            if not manifest.is_resumable("highlights"):
                return None
            windows: dict[str, list[HighlightWindow]] = {}
            total = 0
            for staged in usable:
                path = run_paths["scripts"] / f"{staged.clip.clip_id}_highlights.json"
                if not path.exists():
                    return None
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    items = [
                        HighlightWindow(
                            **{k: item[k] for k in ("clip_id", "start", "end", "energy_score", "type") if k in item}
                        )
                        for item in data.get("highlights", [])
                    ]
                except (json.JSONDecodeError, TypeError, ValueError, KeyError):
                    return None
                windows[staged.clip.clip_id] = items
                total += len(items)
            return {"windows": windows, "count": total}

        resumed = _try_resume_highlights()
        if resumed is not None:
            highlight_windows, total_highlights = resumed["windows"], resumed["count"]
            print(f"      Reusing completed 'highlights' stage")
        else:
            try:
                begin("highlights")
                for staged in usable:
                    source = staged.clip
                    highlights = detect_highlights_from_audio(
                        staged.path,
                        source.clip_id,
                        min_duration=float(getattr(self.config, "clipnova_min_highlight_duration", 15.0)),
                        max_duration=float(getattr(self.config, "clipnova_max_highlight_duration", 60.0)),
                        max_highlights=int(getattr(self.config, "clipnova_max_highlights", 1)),
                    )
                    if not highlights:
                        highlights = [HighlightWindow(clip_id=source.clip_id, start=0.0, end=0.0, energy_score=0.0)]
                    highlight_windows[source.clip_id] = highlights
                    total_highlights += len(highlights)
                    save_highlight_windows(highlights, run_paths["scripts"] / f"{source.clip_id}_highlights.json")
                finish("highlights", {"count": total_highlights, "directory": str(run_paths["scripts"])})
            except Exception as error:
                fail("highlights", error)
                print(f"      [ERROR] {error}")
                return self._empty_result(layout, manifest, started)

        print(f"[4/7] Generating commentary + voiceover...")

        def _try_resume_commentary() -> int | None:
            if not manifest.is_resumable("commentary"):
                return None
            total = 0
            for staged in usable:
                for index, _ in enumerate(highlight_windows[staged.clip.clip_id]):
                    commentary_path = run_paths["scripts"] / f"{staged.clip.clip_id}_{index + 1:02d}_commentary.json"
                    voiceover_path = run_paths["scripts"] / f"{staged.clip.clip_id}_{index + 1:02d}_voiceover.mp3"
                    if not commentary_path.exists() or not voiceover_path.exists():
                        return None
                    total += 1
            return total

        resumed = _try_resume_commentary()
        if resumed is not None:
            total_commentary = resumed
            print(f"      Reusing completed 'commentary' stage")
        else:
            try:
                begin("commentary")
                for staged in usable:
                    source = staged.clip
                    for index, highlight in enumerate(highlight_windows[source.clip_id]):
                        if bool(getattr(self.config, "clipnova_enable_commentary", True)):
                            commentary = generate_commentary_script(
                                source,
                                highlight,
                                energy_threshold=float(getattr(self.config, "clipnova_highlight_energy_threshold", 1.5)),
                                provider=str(getattr(self.config, "clipnova_commentary_provider", "openrouter")),
                            )
                            total_commentary += 1
                            save_commentary(commentary, run_paths["scripts"] / f"{source.clip_id}_{index + 1:02d}_commentary.json")
                            voiceover_path = run_paths["scripts"] / f"{source.clip_id}_{index + 1:02d}_voiceover.mp3"
                            print(f"      {source.clip_id}: synthesizing voiceover...")
                            synthesize_voiceover(
                                commentary.text,
                                voiceover_path,
                                voice=str(getattr(self.config, "clipnova_commentary_voice", "en-US-ChristopherNeural")),
                            )
                finish("commentary", {"count": total_commentary, "directory": str(run_paths["scripts"])})
            except Exception as error:
                fail("commentary", error)
                print(f"      [ERROR] {error}")
                return self._empty_result(layout, manifest, started)

        print(f"[5/7] Rendering vertical clips...")
        run_dir = run_paths["final"]

        def _try_resume_render() -> int | None:
            if not manifest.is_resumable("render"):
                return None
            for staged in usable:
                for index, _ in enumerate(highlight_windows[staged.clip.clip_id]):
                    out_path = run_dir / f"{staged.clip.clip_id}_{index + 1:02d}.mp4"
                    if not out_path.exists():
                        return None
            return len(list(run_dir.glob("*.mp4")))

        resumed = _try_resume_render()
        if resumed is not None:
            rendered = resumed
            print(f"      Reusing completed 'render' stage")
        else:
            try:
                begin("render")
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
                            game_audio_volume=float(getattr(self.config, "clipnova_game_audio_volume", 0.25)),
                            voice_volume=float(getattr(self.config, "clipnova_commentary_volume", 1.0)),
                            max_duration=float(getattr(self.config, "clipnova_max_clip_seconds", 59.0)),
                            target_resolution=tuple(getattr(self.config, "target_resolution", (1080, 1920))),
                        )
                        if final == staged.path:
                            print(f"      Warning: Render failed for {out_path.name}")
                            continue
                        rendered += 1
                        record_used_clip(self.content_root, source)
                finish("render", {"rendered": rendered, "directory": str(run_dir)})
            except Exception as error:
                fail("render", error)
                print(f"      [ERROR] {error}")

        print(f"[6/7] Packaging output...")
        metadata_saved = 0

        def _try_resume_package() -> int | None:
            if not manifest.is_resumable("package"):
                return None
            for staged in usable:
                for index, _ in enumerate(highlight_windows[staged.clip.clip_id]):
                    out_path = run_dir / f"{staged.clip.clip_id}_{index + 1:02d}.mp4"
                    if not out_path.exists():
                        return None
                    stem = out_path.stem
                    if not (run_paths["scripts"] / f"{stem}_metadata.json").exists():
                        return None
                    if not (run_dir / f"{stem}_metadata.txt").exists():
                        return None
                    if not (run_dir / f"{stem}_thumbnail.jpg").exists():
                        return None
            if not (run_dir / "post_metadata.json").exists():
                return None
            return len(list(run_paths["scripts"].glob("*_metadata.json")))

        resumed = _try_resume_package()
        if resumed is not None:
            metadata_saved = resumed
            print(f"      Reusing completed 'package' stage")
        else:
            try:
                begin("package")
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
                        save_metadata(metadata, run_paths["scripts"] / f"{out_path.stem}_metadata.json")
                        save_metadata_text(metadata, run_dir / f"{out_path.stem}_metadata.txt")
                        write_clip_report(
                            run_paths["scripts"] / f"{out_path.stem}_report.json",
                            source=source,
                            clip_path=out_path,
                            highlight=highlight,
                            metadata=metadata,
                        )
                        thumbnail = run_dir / f"{out_path.stem}_thumbnail.jpg"
                        if extract_clip_thumbnail(out_path, thumbnail):
                            generate_thumbnail_variants(thumbnail, run_dir, out_path.stem)
                        _write_post_metadata(run_dir, metadata, out_path, thumbnail)
                        metadata_saved += 1
                finish("package", {"count": metadata_saved, "directory": str(run_dir)})
            except Exception as error:
                fail("package", error)
                print(f"      [ERROR] {error}")

        print(f"[7/7] Validating output...")
        qa_record = {"passed": False, "reason": "no rendered clips", "duration": None, "resolution": None, "fps": None, "audio": False}

        def _try_resume_qa() -> dict | None:
            if not manifest.is_resumable("qa"):
                return None
            qa_path = run_dir / "qa_report.json"
            if not qa_path.exists() or not list(run_dir.glob("*.mp4")):
                return None
            try:
                return json.loads(qa_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, TypeError, ValueError, KeyError):
                return None

        resumed = _try_resume_qa()
        if resumed is not None:
            qa_record = resumed
            print(f"      Reusing completed 'qa' stage")
        else:
            try:
                begin("qa")
                rendered_clips = sorted(run_dir.glob("*.mp4"))
                if rendered_clips:
                    qa_record = validate_clipnova_output(
                        rendered_clips[0],
                        max_duration=float(getattr(self.config, "clipnova_max_clip_seconds", 59.0)),
                        target_resolution=tuple(getattr(self.config, "target_resolution", (1080, 1920))),
                    )
                atomic_write_json(run_dir / "qa_report.json", qa_record)
                finish("qa", {"record": qa_record, "path": str(run_dir / "qa_report.json")})
            except Exception as error:
                fail("qa", error)
                print(f"      Warning: QA skipped: {error}")

        total_time = time.time() - started
        manifest.data["outputs"] = {"video_dir": str(run_dir), "qa": qa_record}
        manifest.write()

        print()
        print("+" + "-" * 50 + "+")
        print(f"  Complete in {total_time:.1f}s  |  {rendered} clip(s) rendered")
        print("  Output: " + str(run_dir))
        print("+" + "-" * 50 + "+")
        print()

        return ClipNovaRunResult(
            run_id=self.run_id,
            manifest_path=layout.manifest_path(self.run_id),
            ingested=len(usable),
            downloaded=sum(1 for s in sources if s.needs_download),
            highlights=total_highlights,
            commentary=total_commentary,
            rendered=rendered,
            reports_dir=run_paths["scripts"],
            final_videos_dir=run_dir,
            total_processing_time=total_time,
            passed_qa=bool(qa_record.get("passed")),
        )

    def _empty_result(self, layout, manifest, started) -> ClipNovaRunResult:
        run_paths = layout.ensure_run(self.run_id)
        manifest.write()
        return ClipNovaRunResult(
            run_id=self.run_id,
            manifest_path=layout.manifest_path(self.run_id),
            ingested=0,
            downloaded=0,
            highlights=0,
            commentary=0,
            rendered=0,
            reports_dir=run_paths["scripts"],
            final_videos_dir=run_paths["final"],
            total_processing_time=time.time() - started,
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