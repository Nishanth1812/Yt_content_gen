"""Build a complete Sideplot production package from a finished script.

This is the front half of the pipeline: read the script, plan the shots,
research and rank real material, write a fully resolved production package,
and hand that package to the existing Sideplot renderer. Everything the
renderer needs is decided here and recorded, so a human can inspect or
override any decision before a frame is rendered.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from core.config import SIDELPLOT_PROFILE, PipelineConfig, SideplotProfile
from pipeline.artifacts import atomic_write_json, atomic_write_text, slugify
from pipeline.audio.elevenlabs_tts import (
    DEFAULT_OUTPUT_FORMAT as ELEVENLABS_DEFAULT_OUTPUT_FORMAT,
    SIDEPLOT_NARRATOR_MODEL,
    SIDEPLOT_NARRATOR_VOICE_ID,
)
from pipeline.sideplot_assets import (
    ResolvedAsset,
    acquire,
    build_providers,
    generated_card,
    is_on_topic,
    load_environment,
    search_authentic_audio,
)
from pipeline.sideplot_asset_ledger import AssetLedger
from pipeline.sideplot_feedback import PlanningCues, annotate_plan
from pipeline.sideplot_media import manifest_url, run_command
from pipeline.sideplot_planner import ScriptPlan, ScenePlan, _detect_genre, plan_from_file
from pipeline.sideplot_runner import run_sideplot
from pipeline.sideplot_story_workflow import BRIEF_FILENAME, SCRIPT_SHA256_FIELD, SCHEMA


def load_approved_script(handoff: str | Path) -> Path:
    """Return a script only when its adjacent approval record binds its bytes."""
    candidate = Path(handoff).expanduser().resolve()
    approval_path = candidate / "approval.json" if candidate.is_dir() else candidate
    try:
        approval = json.loads(approval_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"approved script handoff is unreadable: {approval_path}") from exc
    if not isinstance(approval, dict) or (
        approval.get("schema") != "approved_script/v1"
        or approval.get("status") != "approved"
    ):
        raise ValueError("script handoff is not marked approved")
    production_id = approval.get("production_id")
    script_path = approval_path.parent / "script.txt"
    if not isinstance(production_id, str) or script_path.parent.name != production_id:
        raise ValueError("approved script handoff production ID does not match its folder")
    try:
        script_bytes = script_path.read_bytes()
    except OSError as exc:
        raise ValueError(f"approved script is missing: {script_path}") from exc
    actual_hash = hashlib.sha256(script_bytes).hexdigest()
    if approval.get("script_sha256") != actual_hash:
        raise ValueError("approved script content has changed since approval")
    if not script_bytes.strip():
        raise ValueError("approved script is empty")
    return script_path


# Licences that are documented well enough to publish a real recording.
_PUBLISHABLE_LICENSES = {"public_domain", "cc_by", "cc_by_sa"}
_SFX_RECIPES: dict[str, str] = {
    "radio_static": "anoisesrc=color=brown:amplitude=0.9:duration={duration},highpass=f=180,lowpass=f=4200,afade=t=out:st={fade}:d={fade}",
    "transmission_click": "anoisesrc=color=white:amplitude=1:duration={duration},highpass=f=1600,afade=t=out:st=0:d={duration}",
}


# Fish Audio delivery cue per story beat; fiction gets a real emotional arc, documentary stays level.
_EMOTION_BY_PROFILE: dict[str, dict[str, str]] = {
    "story": {
        "hook": "hushed, curious", "setup": "low, conversational", "escalation": "uneasy, quickening",
        "turn": "sharp, alarmed", "reveal": "whispering, dread", "reframe": "quiet, haunted", "payoff": "flat, chilling",
    },
    "documentary": {"hook": "serious", "reveal": "serious", "payoff": "serious"},
}


@dataclass
class BuildResult:
    """What one script-to-video build produced and what a reviewer must know."""

    output_dir: Path
    package_path: Path
    workspace: Path
    plan: ScriptPlan
    research: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return str(self.research.get("status", ""))


def sideplot_dirs(root: str | Path | None = None) -> dict[str, Path]:
    """The Sideplot folder layout: one folder per finished video, shared caches."""
    return PipelineConfig.get_sideplot_dirs(root)


def _progress(message: str) -> None:
    """Report long-running research steps so a build never looks hung."""
    encoding = getattr(sys.stderr, "encoding", None) or "utf-8"
    print(str(message).encode(encoding, "replace").decode(encoding), file=sys.stderr, flush=True)


_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}\Z", re.IGNORECASE)
#: Fields an older brief might use to carry the narration verbatim. Without a
#: digest, only a byte-exact copy of the whole script proves identity.
_LEGACY_CONTENT_FIELDS = ("narration", "script_text", "script")


def _brief_fiction(script_file: Path, declared: bool | None) -> bool | None:
    """Resolve intent: an explicit caller flag always wins.

    The old/default ``--script`` command passes no flag. A generated brief may
    supply the fiction intent only when it *provably* describes this very
    script: correct schema, declared ``intent.fiction``, a ``next_step`` naming
    this exact path, and a SHA-256 of the exact bytes written to script.txt.
    A matching word count is explicitly *not* proof: a completely rewritten,
    same-length script must not inherit the old brief's intent. A stray or
    factual brief is never used, so existing factual builds are unchanged.

    Older briefs have no digest. They are trusted only when the brief carries
    the narration verbatim, which proves exact content from existing fields;
    otherwise this function declines to guess. ``--fiction`` (or
    ``fiction=True``) stays available for those cases.
    """
    if declared is not None:
        return bool(declared)
    brief = script_file.with_name(BRIEF_FILENAME)
    if not brief.is_file():
        return None
    try:
        data = json.loads(brief.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, Mapping) or data.get("schema") != SCHEMA:
        return None
    intent = data.get("intent")
    if not isinstance(intent, Mapping) or intent.get("fiction") is not True:
        return None
    if not _brief_names_script(data.get("next_step"), script_file, brief.parent):
        return None

    try:
        script_bytes = script_file.read_bytes()
    except OSError:
        return None

    if SCRIPT_SHA256_FIELD in data:
        digest = data.get(SCRIPT_SHA256_FIELD)
        # A present-but-broken digest is a damaged proof, not a legacy brief.
        if not isinstance(digest, str) or not _SHA256_HEX_RE.fullmatch(digest):
            return None
        # A mismatch is not a declaration of fact: it is the absence of proof,
        # so leave disclosure to the planner's genre fallback (None).
        if hashlib.sha256(script_bytes).hexdigest() != digest.lower():
            return None
        return True

    for field in _LEGACY_CONTENT_FIELDS:
        value = data.get(field)
        if isinstance(value, str) and value.encode("utf-8") == script_bytes:
            return True
    return None


def _brief_names_script(command: Any, script_file: Path, brief_dir: Path) -> bool:
    """True only when a brief's ``next_step`` command targets ``script_file``."""
    try:
        tokens = shlex.split(str(command or ""), posix=False)
    except ValueError:
        return False
    for index, token in enumerate(tokens[:-1]):
        if token != "--script":
            continue
        candidate = Path(tokens[index + 1].strip("\"'")).expanduser()
        if not candidate.is_absolute():
            candidate = brief_dir / candidate
        try:
            return candidate.resolve() == script_file
        except OSError:
            return False
    return False


def _effective_fiction(scenes: Sequence[ScenePlan], fiction: bool | None) -> bool:
    """The fiction value the plan, package and metadata must agree on."""
    if fiction is not None:
        return bool(fiction)
    return bool(_detect_genre(" ".join(scene.narration for scene in scenes))[1].get("fiction"))


def build_from_script(
    script_path: str | Path,
    *,
    output_root: str | Path | None = None,
    topic: str = "",
    content_id: str = "",
    series: str = "",
    fiction: bool | None = None,
    overrides: Mapping[str, Any] | None = None,
    profile: SideplotProfile | None = None,
    force: bool = False,
    providers: Sequence[Any] | None = None,
    allow_generated_cards: bool = True,
    dry_run: bool = False,
    cues: PlanningCues | None = None,
) -> BuildResult:
    """Turn one script file into a reviewed 9:16 video package.

    ``fiction`` is the caller's declared intent and wins over every guess. When
    it is unset, only a generated story brief that provably belongs to this very
    script may supply it (see :func:`_brief_fiction`); otherwise the planner's
    genre-keyword fallback stays in place for older callers.
    """
    load_environment()
    profile = profile or SIDELPLOT_PROFILE
    script_file = Path(script_path).expanduser().resolve()
    if not script_file.is_file():
        raise FileNotFoundError(f"Script not found: {script_file}")
    resolved_fiction = _brief_fiction(script_file, fiction)
    plan = plan_from_file(
        script_file, topic=topic, content_id=content_id, series=series, profile=profile, fiction=resolved_fiction
    )
    effective_fiction = _effective_fiction(plan.scenes, resolved_fiction)
    applied = _apply_overrides(plan, overrides or _load_overrides(script_file), profile=profile)
    # The analytics block is attached after overrides so the recorded plan is
    # the plan that will be rendered. It is evidence and advice only, so it is
    # deliberately left out of the cache fingerprint: refreshing retention
    # curves must never invalidate media the build already paid for.
    plan = annotate_plan(applied["plan"], cues)
    applied = {**applied, "plan": plan}
    folders = sideplot_dirs()
    folder = slugify(plan.content_id, 48)
    # Finished videos get their own folder under Sideplot/Videos; the plan, the
    # package and the media live in the work tree, and both share one cache.
    workspace = Path(output_root).expanduser() if output_root else folders["work"] / folder / applied["fingerprint"]
    videos_root = folders["videos"] if not output_root else workspace
    cache_root = folders["cache"] if not output_root else workspace.parent
    media = workspace / "media"
    media.mkdir(parents=True, exist_ok=True)
    atomic_write_text(workspace / "script.txt", script_file.read_text(encoding="utf-8"))
    atomic_write_json(workspace / "plan.json", plan.to_dict())
    atomic_write_json(workspace / "overrides.json", dict(applied["overrides"]))

    warnings = list(plan.warnings)
    assets, research = _resolve_media(plan, applied, media, cache_root, profile, providers, allow_generated_cards)
    warnings.extend(research["warnings"])
    require_rights_resolved(assets)
    package = _build_package(plan, applied, assets, research, profile, fiction=effective_fiction)
    package_path = workspace / "package.json"
    atomic_write_json(package_path, package)
    report = {
        "content_id": plan.content_id,
        "topic": plan.topic,
        # Declared intent (an explicit flag or a provably matching generated
        # brief). None means the caller left disclosure to the planner's genre
        # fallback. The effective value travels in the package's `intent`, and
        # this field is the reviewer/audit trail for where it came from.
        "fiction": resolved_fiction,
        "status": "planned" if dry_run else "rendered",
        "script": str(script_file),
        "package": str(package_path),
        "assets": [asset.to_manifest() for asset in assets],
        "recommendations": research["recommendations"],
        "warnings": warnings,
        "retention": plan.retention,
        "authentic_audio_requests": list(plan.authentic_audio_requests),
    }
    atomic_write_json(workspace / "research_report.json", report)
    if dry_run:
        return BuildResult(output_dir=workspace, package_path=package_path, workspace=workspace, plan=plan, research=report)

    output = run_sideplot(
        package_path,
        force_refresh=force,
        output_root=videos_root,
        cache_root=cache_root,
        cues=cues,
    )
    report["status"] = "rendered"
    report["output_dir"] = str(output)
    atomic_write_json(workspace / "research_report.json", report)
    atomic_write_json(output / "research_report.json", report)
    return BuildResult(output_dir=output, package_path=package_path, workspace=workspace, plan=plan, research=report)


def _load_overrides(script_file: Path) -> dict[str, Any]:
    for name in (script_file.with_suffix(".overrides.json"), script_file.parent / "sideplot.overrides.json"):
        if name.is_file():
            return json.loads(name.read_text(encoding="utf-8"))
    return {}


def _apply_overrides(
    plan: ScriptPlan, overrides: Mapping[str, Any], *, profile: SideplotProfile
) -> dict[str, Any]:
    """Fold human decisions and environment choices into the plan."""
    from dataclasses import replace as dataclass_replace

    scenes = list(plan.scenes)
    per_scene = overrides.get("scenes", {}) if isinstance(overrides.get("scenes"), Mapping) else {}
    for key, patch in per_scene.items():
        if not isinstance(patch, Mapping):
            continue
        index = int(str(key).lstrip("scene_ ").strip() or 0) - 1
        if not 0 <= index < len(scenes):
            raise ValueError(f"Override targets unknown scene: {key}")
        current = scenes[index]
        changes: dict[str, Any] = {}
        if patch.get("use_asset"):
            changes["preferred_asset"] = "image"
            changes["allow_image"] = True
        if patch.get("visual"):
            changes["visual_queries"] = tuple(str(patch["visual"]).split("|"))
        if patch.get("text") is not None:
            changes["text_overlay"] = str(patch["text"])
        if patch.get("sfx") is not None:
            changes["sfx"] = tuple(str(patch["sfx"]).split("|"))
        if patch.get("music_intensity") is not None:
            changes["music_intensity"] = float(patch["music_intensity"])
        if patch.get("hold_after") is not None:
            changes["hold_after"] = float(patch["hold_after"])
        scenes[index] = dataclass_replace(current, **changes)
    # Word timing is the one caption decision that changes what the render
    # needs, so an unsupported value fails here rather than reaching the
    # renderer as a silent estimate.
    caption_timing = str(overrides.get("caption_timing", "") or "").strip().lower()
    if caption_timing not in {"", "scribe", "narration"}:
        raise ValueError(
            f"caption_timing {caption_timing!r} is not supported for a script build; "
            "use 'scribe' (measured word timing), 'narration' (estimated), or render "
            "a package that supplies captions.word_timing_file"
        )
    caption_max_words = int(overrides.get("caption_max_words", profile.caption_max_words))
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "plan": plan.to_dict(),
                "overrides": dict(overrides),
                "caption_max_words": caption_max_words,
            },
            sort_keys=True,
            default=str,
        ).encode("utf-8")
    ).hexdigest()[:12]
    return {
        "scenes": tuple(scenes),
        "overrides": dict(overrides),
        "caption_max_words": caption_max_words,
        "fingerprint": fingerprint,
        "plan": dataclass_replace(plan, scenes=tuple(scenes)),
    }


def _resolve_media(
    plan: ScriptPlan,
    applied: Mapping[str, Any],
    media: Path,
    cache_root: Path,
    profile: SideplotProfile,
    providers: Sequence[Any] | None,
    allow_generated_cards: bool,
) -> tuple[list[ResolvedAsset], dict[str, Any]]:
    """Source a visual for every shot plus the bed, SFX and any real recording."""
    scenes: tuple[ScenePlan, ...] = applied["scenes"]
    # Shared with every other build, so a re-planned script reuses the media it
    # already paid for.
    cache = Path(cache_root) / "assets"
    chosen_providers = list(providers) if providers is not None else build_providers(profile)
    resolved: list[ResolvedAsset] = []
    warnings: list[str] = []
    seen_titles: set[str] = set()
    # Footage used by recent videos is off limits (cooldown window), so the same
    # Jupiter/cafe/mansion clip does not open video after video.
    ledger = AssetLedger(Path(cache_root) / "asset_ledger.json", video_id=plan.content_id)
    used_hashes: set[str] = set()
    used_identities: set[str] = set(ledger.recent_identities())
    # A source proven unusable for one shot is not retried for the next: the
    # build moves on to the next ranked candidate instead.
    rejected_identities: set[str] = set()
    used_scene_assets: set[str] = set()

    for index, scene in enumerate(scenes):
        asset_id = f"visual_{index + 1:02d}"
        forced = _forced_asset(applied, index, media)
        if forced:
            resolved.append(forced)
            used_scene_assets.add(asset_id)
            continue
        _progress(f"[{index + 1}/{len(scenes)}] {scene.scene_id}: sourcing {scene.preferred_asset} for {scene.visual_queries[0]!r}")
        try:
            asset = acquire(
                scene,
                chosen_providers,
                destination=media,
                cache_dir=cache,
                asset_id=asset_id,
                profile=profile,
                seen_titles=seen_titles,
                used_hashes=used_hashes,
                used_identities=used_identities,
                rejected_identities=rejected_identities,
                ledger=ledger,
            )
        except (LookupError, RuntimeError) as error:
            # One unusable source must not end the build: the shot falls back to
            # a labelled card and the report says why. The hook and payoff are
            # what viewers see first and last, so they get a broader re-query and
            # then a real clip from elsewhere in the video before any card.
            if not allow_generated_cards:
                raise
            asset = None
            if scene.purpose in _NO_CARD_PURPOSES:
                asset = _recover_key_shot(
                    scene, asset_id, resolved, chosen_providers, media, cache, profile, seen_titles,
                    used_hashes, used_identities, rejected_identities, ledger,
                )
            if asset is None:
                warnings.append(f"{error} Generated a labelled typographic card instead.")
                asset = generated_card(scene, media / f"{asset_id}_card.jpg", profile=profile)
                if scene.purpose in _NO_CARD_PURPOSES:
                    warnings.append(f"{scene.scene_id}: {scene.purpose} shot has only a generated card; source real footage before publishing.")
        resolved.append(asset)
        used_scene_assets.add(asset_id)

    for index, scene in enumerate(scenes):
        if scene.purpose in _NO_CARD_PURPOSES and resolved[index].generated:
            donor = next((a for a in resolved[min(index + 2, len(scenes)):] if not a.generated), None) \
                or next((a for a in reversed(resolved[:max(index - 1, 0)]) if not a.generated), None)
            if donor is not None:
                resolved[index] = replace(donor, asset_id=resolved[index].asset_id, scene_id=scene.scene_id,
                                          provenance_note=f"{donor.provenance_note} Reused from {donor.scene_id}.".strip())
                warnings.append(f"{scene.scene_id}: {scene.purpose} shot reuses footage from {donor.scene_id} instead of a card.")
    ledger.save()
    bed = _music_bed(applied, scenes, media, profile)
    if bed is not None:
        resolved.append(bed)
    for name in sorted({sfx for scene in scenes for sfx in scene.sfx}):
        produced = _sfx_asset(name, media, profile)
        if produced is not None:
            resolved.append(produced)

    authentic, recommendations, auth_warnings = _authentic_audio(plan, scenes, media, cache, profile)
    resolved.extend(authentic)
    warnings.extend(auth_warnings)
    return resolved, {"warnings": warnings, "recommendations": recommendations, "providers": [p.name for p in chosen_providers]}


def require_rights_resolved(assets: Sequence[ResolvedAsset]) -> None:
    """Unresolved rights are a build blocker, never a note in the public credits."""
    unresolved = [a.asset_id for a in assets if str(a.license or "unknown").strip().lower() in {"", "unknown", "license unknown"}]
    if unresolved:
        raise ValueError("rights unresolved (license unknown) for: " + ", ".join(unresolved))


_NO_CARD_PURPOSES = frozenset({"hook", "payoff"})


def _recover_key_shot(
    scene: ScenePlan, asset_id: str, resolved: list[ResolvedAsset], providers: Sequence[Any], media: Path,
    cache: Path, profile: SideplotProfile, seen_titles: set[str], used_hashes: set[str],
    used_identities: set[str], rejected_identities: set[str], ledger: AssetLedger,
) -> ResolvedAsset | None:
    """Real footage for a hook/payoff shot: broader queries first, then a reused clip from this video."""
    broader = tuple(dict.fromkeys(
        [" ".join(scene.keywords[:3]), *scene.entities[:2], " ".join(scene.narration.split()[:4])] ))
    broader = tuple(query for query in broader if query.strip())
    if broader:
        try:
            return acquire(
                replace(scene, visual_queries=broader), providers, destination=media, cache_dir=cache,
                asset_id=asset_id, profile=profile, seen_titles=seen_titles, used_hashes=used_hashes,
                used_identities=used_identities, rejected_identities=rejected_identities, ledger=ledger,
            )
        except (LookupError, RuntimeError):
            pass
    real = [a for a in resolved if not a.generated and a.media_type in {"video", "image"} and a.role != "music"]
    if not real:
        return None
    # Prefer the most recent real visual (it is not adjacent to a hook; for a payoff pick an earlier one).
    donor = real[-2] if scene.purpose == "payoff" and len(real) > 1 else real[0]
    return replace(donor, asset_id=asset_id, scene_id=scene.scene_id,
                   provenance_note=f"{donor.provenance_note} Reused from {donor.scene_id}.".strip())


def _forced_asset(applied: Mapping[str, Any], index: int, media: Path) -> ResolvedAsset | None:
    override = (applied["overrides"].get("scenes") or {}).get(str(index + 1)) or (applied["overrides"].get("scenes") or {}).get(f"scene_{index + 1:02d}")
    if not isinstance(override, Mapping) or not override.get("use_asset"):
        return None
    source = Path(str(override["use_asset"])).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Override asset does not exist: {source}")
    media_type = "image" if source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} else "video"
    # The package may only reference files inside its own directory, so a
    # supplied asset is copied in rather than linked.
    target = media / f"override_{index + 1:02d}{source.suffix.lower()}"
    media.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return ResolvedAsset(
        asset_id=f"visual_{index + 1:02d}",
        scene_id=f"scene_{index + 1:02d}",
        path=target,
        media_type=media_type,
        role="illustrative",
        provider="supplied",
        title=source.name,
        license="supplied_by_operator",
        author="",
        source_url="",
        provenance_note="Supplied by the operator through scene overrides.",
    )


def _music_bed(
    applied: Mapping[str, Any], scenes: Sequence[ScenePlan], media: Path, profile: SideplotProfile
) -> ResolvedAsset | None:
    """A restrained bed under the narration, from the library or generated."""
    override = applied["overrides"].get("music")
    intensity = max((scene.music_intensity for scene in scenes), default=0.4)
    target = media / "music_bed.wav"
    if override:
        source = Path(str(override)).expanduser()
        if not source.is_file():
            raise FileNotFoundError(f"Music override does not exist: {source}")
        shutil.copyfile(source, target)
        return ResolvedAsset(
            asset_id="music_bed", scene_id="", path=target, media_type="audio", role="music",
            provider="supplied", title=source.name, license="supplied_by_operator", author="",
            source_url="", provenance_note="Music supplied by the operator.",
        )
    if intensity < 0.3:
        return None
    from pipeline.background_music_mixer import BackgroundMusicMixer

    mood = "brooding" if intensity < 0.6 else "tense"
    mixer = BackgroundMusicMixer()
    produced = mixer.provide_bed(sum(scene.estimated_duration for scene in scenes) + 4.0, mood, str(target))
    if produced is None:
        return None
    return ResolvedAsset(
        asset_id="music_bed", scene_id="", path=produced, media_type="audio", role="music",
        provider="generated" if mixer.select_music("", 10, mood) is None else "local_library",
        title=f"{mood} bed", license="generated_bed" if mixer.select_music("", 10, mood) is None else "local_library",
        author="", source_url="",
        provenance_note="Procedurally generated bed; replace with a licensed track for publishing.",
        media={"duration_seconds": sum(scene.estimated_duration for scene in scenes) + 4.0},
    )


def _sfx_asset(name: str, media: Path, profile: SideplotProfile) -> ResolvedAsset | None:
    """Use a supplied effect when the library has one, else synthesise the two
    restrained sounds Sideplot actually needs."""
    for suffix in (".wav", ".mp3"):
        candidate = Path(os.getenv("SIDEPLOT_SFX_DIR", "")) / f"{name}{suffix}" if os.getenv("SIDEPLOT_SFX_DIR") else None
        if candidate and candidate.is_file():
            target = media / f"sfx_{name}{suffix}"
            shutil.copyfile(candidate, target)
            return ResolvedAsset(
                asset_id=f"sfx_{name}", scene_id="", path=target, media_type="audio", role="ambience",
                provider="local_library", title=candidate.name, license="local_library", author="",
                source_url="", provenance_note="Supplied effect from the local SFX library.",
            )
    recipe = _SFX_RECIPES.get(name)
    if not recipe:
        return None
    duration = 2.0 if name == "radio_static" else 0.25
    target = media / f"sfx_{name}.wav"
    target.parent.mkdir(parents=True, exist_ok=True)
    fade = round(duration * 0.4, 2)
    run_command(
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", recipe.format(duration=duration, fade=fade),
            "-ac", "2", "-ar", "48000", str(target),
        ]
    )
    return ResolvedAsset(
        asset_id=f"sfx_{name}", scene_id="", path=target, media_type="audio", role="ambience",
        provider="generated", title=name.replace("_", " "), license="generated_sfx", author="",
        source_url="", provenance_note="Synthesised effect; replace with a recorded one for publishing.",
        media={"duration_seconds": duration},
    )


def _authentic_audio(
    plan: ScriptPlan,
    scenes: Sequence[ScenePlan],
    media: Path,
    cache: Path,
    profile: SideplotProfile,
) -> tuple[list[ResolvedAsset], list[dict[str, Any]], list[str]]:
    """Use a real recording only when the archive documents its rights.

    Anything unlicensed is reported as a recommendation instead of being
    quietly inserted into a video the operator may publish.
    """
    wanted = [scene for scene in scenes if scene.authentic_audio]
    if not wanted:
        return [], [], []
    terms = [entity for entity in (plan.metadata.get("youtube_tags") or []) if entity]
    terms += [part.strip() for part in re.split(r"[/]", plan.topic) if part.strip()]
    queries = [term for term in terms[:4] if term] or [plan.topic]
    approved: list[ResolvedAsset] = []
    recommendations: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        candidates = search_authentic_audio(queries)
    except Exception as error:
        return [], [], [f"Authentic audio search failed: {type(error).__name__}"]
    for candidate in candidates:
        on_topic = is_on_topic(candidate, terms)
        entry = {
            "title": candidate.title,
            "source_url": candidate.url,
            "page_url": candidate.page_url,
            "license": candidate.license,
            "duration_seconds": candidate.duration_seconds,
            "on_topic": on_topic,
        }
        if not on_topic:
            continue
        if candidate.license not in _PUBLISHABLE_LICENSES:
            entry["note"] = "Rights are not documented for automatic use; add it through overrides.json to include it."
            if len(recommendations) < 3:
                recommendations.append(entry)
            continue
        asset = acquire(
            ScenePlan(
                scene_id=scenes[0].scene_id if scenes else "scene_01",
                narration=wanted[0].narration,
                purpose="setup",
                estimated_duration=wanted[0].estimated_duration,
                visual_queries=queries,
                preferred_asset="video",
                allow_image=True,
                allow_graphic=False,
            ),
            [_ArchiveProviderAdapter(candidate)],
            destination=media,
            cache_dir=cache,
            asset_id="authentic_source",
            profile=profile,
        )
        asset.role = "authentic_source"
        asset.provenance_note = f"Internet Archive recording: {candidate.provenance}. License: {candidate.license}."
        approved.append(asset)
        break
    if not approved and not recommendations:
        warnings.append("No authentic recording was found for the scenes that reference a real sound.")
    return approved, recommendations, warnings


class _ArchiveProviderAdapter:
    """Expose a single already-searched recording as a provider."""

    name = "internet_archive"

    def __init__(self, candidate: Any):
        self._candidate = candidate

    def search(self, query: str, *, media_type: str = "audio", limit: int = 1) -> list[Any]:
        return [self._candidate] if media_type == self._candidate.media_type else []


def _build_package(
    plan: ScriptPlan,
    applied: Mapping[str, Any],
    assets: Sequence[ResolvedAsset],
    research: Mapping[str, Any],
    profile: SideplotProfile,
    fiction: bool | None = None,
) -> dict[str, Any]:
    """Assemble the validated production package the renderer already consumes.

    ``fiction`` is the resolved intent; it keeps the delivery cues, look and the
    recorded ``intent`` in step with the metadata disclosure. Only a direct
    caller that leaves it unset falls back to the old genre keyword vote.
    """
    scenes: tuple[ScenePlan, ...] = applied["scenes"]
    by_scene = {asset.scene_id: asset for asset in assets if asset.scene_id}
    scene_specs: list[dict[str, Any]] = []
    voice_override = applied["overrides"].get("voice")
    is_fiction = _effective_fiction(scenes, fiction)
    emotion_profile = (voice_override or {}).get("emotion_profile") if isinstance(voice_override, Mapping) else None
    emotions = _EMOTION_BY_PROFILE.get(emotion_profile or ("story" if is_fiction else "documentary"), _EMOTION_BY_PROFILE["documentary"])
    for index, scene in enumerate(scenes):
        asset = by_scene.get(scene.scene_id)
        if asset is None:
            raise ValueError(f"{scene.scene_id}: no visual asset was resolved")
        overlays: list[dict[str, Any]] = []
        if scene.text_overlay:
            overlays.append({"text": scene.text_overlay, "start": 0.15, "end": max(0.6, min(2.4, scene.estimated_duration * 0.7)), "position": scene.overlay_position})
        if scene.caveat and scene.caveat != scene.text_overlay:
            overlays.append({"text": scene.caveat, "start": 0.15, "end": max(0.6, min(1.8, scene.estimated_duration * 0.5)), "position": "bottom"})
        spec: dict[str, Any] = {
            "id": scene.scene_id,
            "narration": scene.narration,
            "duration_hint": scene.estimated_duration,
            "visual_asset_id": asset.asset_id,
            "transition": scene.transition,
            "purpose": scene.purpose,
        }
        if scene.motion != "static" or asset.media_type == "image":
            spec["visual_motion"] = scene.motion if asset.media_type == "image" else "static"
        if scene.hold_after > 0:
            spec["hold_after"] = scene.hold_after
        spec["emotion"] = emotions.get(scene.purpose, "calm")
        if overlays:
            spec["overlays"] = overlays
        scene_specs.append(spec)

    asset_specs: list[dict[str, Any]] = []
    for asset in assets:
        spec = {
            "id": asset.asset_id,
            "type": asset.media_type,
            "acquisition": "supplied",
            "role": asset.role,
            "path": _relative_media_path(asset),
            "license": asset.license or "unknown",
        }
        if asset.author:
            spec["author"] = asset.author
        # Supplied assets are rendered from this package, so their provenance
        # has to travel with it: the runner's asset manifest and the upload
        # credits can only repeat what the package recorded.
        if asset.source_url:
            spec["source_url"] = manifest_url(asset.source_url)
        if asset.page_url:
            spec["page_url"] = manifest_url(asset.page_url)
        if asset.role == "authentic_source":
            spec["provenance_note"] = asset.provenance_note
        elif asset.provider not in {"generated", "supplied"} and asset.provenance_note:
            spec["provenance_note"] = asset.provenance_note
        asset_specs.append(spec)

    sound_design: dict[str, Any] = {
        "duck_db": profile.duck_db,
        "bed_gain_db": profile.bed_gain_db,
    }
    if any(asset.role == "music" for asset in assets):
        sound_design["music_asset_id"] = "music_bed"
        sound_design["music_gain_db"] = profile.music_gain_db
    authentic = [asset for asset in assets if asset.role == "authentic_source"]
    for asset in authentic:
        for scene in scenes:
            if scene.authentic_audio:
                sound_design.setdefault("source_events", []).append(
                    {
                        "asset_id": asset.asset_id,
                        "scene_id": scene.scene_id,
                        "offset_start": 0.0,
                        "offset_end": round(min(2.5, max(0.6, scene.estimated_duration * 0.7)), 2),
                        "gain_db": profile.source_gain_db,
                        "fade_out": 0.25,
                    }
                )
                break
    for index, scene in enumerate(scenes):
        if not scene.sfx:
            continue
        event = next((item for item in assets if item.asset_id == f"sfx_{scene.sfx[0]}"), None)
        if event is None:
            continue
        length = 0.4 if event.provider == "generated" else min(1.2, scene.estimated_duration * 0.4)
        sound_design.setdefault("source_events", []).append(
            {
                "asset_id": event.asset_id,
                "scene_id": scene.scene_id,
                "offset_start": 0.0,
                "offset_end": round(max(0.2, min(length, scene.estimated_duration * 0.5)), 2),
                "gain_db": profile.sfx_gain_db,
                "fade_out": 0.2,
            }
        )
    for index, scene in enumerate(scenes):
        if scene.silence_after <= 0 or index == len(scenes) - 1:
            continue
        sound_design.setdefault("silence_events", []).append(
            {
                "scene_id": scene.scene_id,
                "offset_start": 0.0,
                "offset_end": round(min(0.4, max(0.2, scene.estimated_duration * 0.35)), 2),
            }
        )

    metadata = dict(plan.metadata)
    # A hand-written title/tags/caption in overrides.json beats generated copy.
    custom = applied["overrides"].get("metadata")
    if isinstance(custom, Mapping):
        metadata.update({key: value for key, value in custom.items() if key in metadata})
    cover: dict[str, Any] = {"frame_time": round(min(1.0, max(0.3, plan.target_duration * 0.05)), 2)}
    # The runner sets the story's own hook line on the default cover; an
    # operator can replace it without touching the render.
    cover_text = str(applied["overrides"].get("cover_text", "") or "").strip()
    if cover_text:
        cover["text"] = cover_text

    package: dict[str, Any] = {
        "schema_version": 1,
        "content_id": plan.content_id,
        "series": plan.series,
        "topic": plan.topic,
        # The effective intent travels with the package so the runner and the
        # upload can keep a mandatory disclosure even if metadata overrides
        # replace the generated copy. A hand-authored package without intent is
        # still valid; its copy is preserved verbatim.
        "intent": {"fiction": is_fiction},
        "platforms": list(applied["overrides"].get("platforms", ["instagram_reels", "youtube_shorts"])),
        "target_duration": plan.target_duration,
        "format": {"resolution": f"{profile.width}x{profile.height}", "fps": profile.fps, "look": applied["overrides"].get("look", "noir" if is_fiction else "cinematic")},
        # Scope: only NEW packages bake the user-selected Lily/v3 identity in.
        # Delivery settings and the legacy fallback live in the TTS config,
        # keyed on the resolved model, so older packages that already carry
        # George/Flash keep their exact request and paid cache entries. Leaving
        # the identity here (rather than in a global default) is what preserves
        # operator env overrides on packages without an explicit voice block.
        "voice": {
            "provider": "elevenlabs",
            "voice_id": SIDEPLOT_NARRATOR_VOICE_ID,
            "model": SIDEPLOT_NARRATOR_MODEL,
            "output_format": ELEVENLABS_DEFAULT_OUTPUT_FORMAT,
            "style": applied["overrides"].get("voice_style", "calm documentary narration"),
        },
        "scenes": scene_specs,
        "assets": asset_specs,
        "captions": {
            "enabled": True,
            "style": "sideplot_default",
            # New builds measure word timing from the finished narration
            # (NVIDIA Parakeet) so captions land on real words. 'narration'
            # stays available as the explicit estimate-only opt-out.
            "timing": applied["overrides"].get("caption_timing", "scribe"),
            "max_words": applied["caption_max_words"],
            "emphasis_words": list(plan.emphasis_words)[:8],
        },
        "sound_design": sound_design,
        "branding": {"name": profile.brand_name, "handle": profile.brand_handle, "logo_position": "top_left"},
        "loop": {"enabled": False},
        "cover": cover,
        "metadata": metadata,
    }
    if isinstance(voice_override, Mapping):
        # String overrides keep their old behaviour. Typed v3 overrides
        # (``tags`` as a list, ``use_speaker_boost`` as a bool) must survive the
        # build too, otherwise an operator could not override the new profile.
        for key, value in voice_override.items():
            if isinstance(value, str):
                package["voice"][key] = value
            elif key == "tags" and isinstance(value, (list, tuple)):
                package["voice"][key] = [str(tag) for tag in value]
            elif key == "use_speaker_boost" and isinstance(value, bool):
                package["voice"][key] = value
    hook_text = applied["overrides"].get("hook_text") or plan.hook_overlay
    if hook_text:
        package["hook"] = {"narration": scene_specs[0]["narration"], "overlay_text": str(hook_text)}
        if authentic:
            package["hook"]["audio_asset"] = authentic[0].asset_id
            package["hook"]["audio_gain_db"] = profile.source_gain_db
    if research.get("recommendations"):
        package["sources"] = [
            {"title": item["title"], "url": item["page_url"] or item["source_url"], "note": item.get("note", "")}
            for item in research["recommendations"]
        ]
    return package


def _relative_media_path(asset: ResolvedAsset) -> str:
    return f"media/{Path(asset.path).name}"
